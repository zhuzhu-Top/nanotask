"""Unit tests for native AntigravityProvider (Cloud Code Assist v1internal direct protocol)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from nanotask.core import Message, ToolResult, ToolSpec
from nanotask.providers import AntigravityProvider, ProviderAuthError


def _sse_body(*events: dict[str, Any]) -> bytes:
    return "".join(f"data: {json.dumps(ev)}\n\n" for ev in events).encode("utf-8")


@pytest.mark.asyncio
async def test_antigravity_provider_health_and_two_turn_thought_signature() -> None:
    captured_requests: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        captured_requests.append((req.url.path, body, dict(req.headers)))

        if req.url.path == "/v1internal:fetchAvailableModels":
            return httpx.Response(
                200,
                json={
                    "models": {
                        "gemini-4-neon-high": {"displayName": "Gemini Neon (High)"},
                        "claude-opus-5-5-high": {"displayName": "Claude Opus 5.5 (High)"},
                        "tab_internal_hidden": {"displayName": "Internal"},
                        "no_display_hidden": {},
                    }
                },
            )

        if req.url.path == "/v1internal:streamGenerateContent":
            if len([r for r in captured_requests if r[0].endswith("streamGenerateContent")]) == 1:
                return httpx.Response(
                    200,
                    headers={"Content-Type": "text/event-stream"},
                    content=_sse_body(
                        {
                            "response": {
                                "candidates": [{
                                    "content": {
                                        "role": "model",
                                        "parts": [
                                            {"text": "Let me look up alpha.", "thought": True},
                                            {
                                                "functionCall": {
                                                    "id": "call_ag_1",
                                                    "name": "lookup",
                                                    "args": {"key": "alpha"},
                                                },
                                                "thoughtSignature": "SIG_BASE64_TOKEN_XYZ==",
                                            },
                                        ],
                                    },
                                    "finishReason": "STOP",
                                }],
                                "usageMetadata": {
                                    "promptTokenCount": 120,
                                    "cachedContentTokenCount": 80,
                                    "candidatesTokenCount": 18,
                                    "thoughtsTokenCount": 12,
                                },
                            }
                        }
                    ),
                )
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=_sse_body(
                    {
                        "response": {
                            "candidates": [{
                                "content": {"role": "model", "parts": [{"text": "Result is "}, {"text": "42."}]}
                            }],
                        }
                    },
                    {
                        "response": {
                            "candidates": [{
                                "content": {"role": "model", "parts": [{"text": "", "thoughtSignature": "SIG_FINAL"}]},
                                "finishReason": "STOP",
                            }],
                            "usageMetadata": {
                                "promptTokenCount": 210,
                                "cachedContentTokenCount": 160,
                                "candidatesTokenCount": 6,
                                "thoughtsTokenCount": 0,
                            },
                        }
                    },
                ),
            )
        raise AssertionError(f"Unexpected path: {req.url.path}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        prov = AntigravityProvider(
            model="gemini-4-neon-high",
            access_token="test-token-123456",
            reasoning_effort="high",
            client=client,
        )
        cap = await prov.health()
        assert cap.healthy is True
        assert cap.models == ("claude-opus-5-5-high", "gemini-4-neon-high")

        tool = ToolSpec(
            name="lookup",
            description="Look up a key",
            parameters={
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "key": {"type": ["string", "null"], "description": "Lookup key", "default": "x"},
                },
                "required": ["key"],
            },
        )
        deltas: list[str] = []
        thoughts: list[str] = []
        r1 = await prov.complete(
            "Be concise.",
            [Message.user("Look up alpha")],
            [tool],
            cache_key="thread_test_1",
            on_delta=deltas.append,
            on_thought=thoughts.append,
        )
        assert len(r1.tool_calls) == 1
        assert r1.tool_calls[0].id == "call_ag_1"
        assert r1.tool_calls[0].name == "lookup"
        assert r1.usage.input_tokens == 120
        assert r1.usage.cached_tokens == 80
        assert r1.metadata["reasoning_summary"] == "Let me look up alpha."
        assert thoughts == ["Let me look up alpha."]
        assert any(p.get("thoughtSignature") == "SIG_BASE64_TOKEN_XYZ==" for p in r1.metadata["antigravity_parts"])

        # Schema sanitization check on Turn 1 request
        _, req1_body, req1_hdrs = captured_requests[1]
        assert req1_hdrs["x-aicode-account-track"] == "consumer"
        assert req1_body["project"] == "aicode-consumers"
        decl_params = req1_body["request"]["tools"][0]["functionDeclarations"][0]["parameters"]
        assert "$schema" not in decl_params and "additionalProperties" not in decl_params
        assert decl_params["properties"]["key"] == {"type": "STRING", "nullable": True, "description": "Lookup key"}
        assert req1_body["request"]["generationConfig"]["thinkingConfig"] == {
            "includeThoughts": True,
            "thinkingLevel": "HIGH",
        }

        # Turn 2: replay assistant message with metadata + tool response -> preserves thoughtSignature + sessionId!
        r2 = await prov.complete(
            "Be concise.",
            [
                Message.user("Look up alpha"),
                Message.assistant(r1.text, tool_calls=r1.tool_calls, metadata=r1.metadata),
                Message.tool(ToolResult.ok("42", call_id="call_ag_1", name="lookup")),
            ],
            [tool],
            cache_key="thread_test_1",
            on_delta=deltas.append,
        )
        assert r2.text == "Result is 42."
        assert "".join(deltas) == "Result is 42."
        _, req2_body, _ = captured_requests[2]
        assert req2_body["request"]["sessionId"] == req1_body["request"]["sessionId"]
        model_turn = req2_body["request"]["contents"][1]
        assert model_turn["role"] == "model"
        assert any(p.get("thoughtSignature") == "SIG_BASE64_TOKEN_XYZ==" for p in model_turn["parts"])
        tool_turn = req2_body["request"]["contents"][2]
        assert tool_turn["role"] == "user"
        assert tool_turn["parts"][0]["functionResponse"] == {
            "id": "call_ag_1",
            "name": "lookup",
            "response": {"result": "42"},
        }


@pytest.mark.asyncio
async def test_antigravity_provider_auth_error_on_401() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid OAuth token"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        prov = AntigravityProvider(model="gemini-4-neon-low", access_token="bad-token", client=client)
        with pytest.raises(ProviderAuthError, match="HTTP 401"):
            await prov.complete("sys", [Message.user("hi")], [])
