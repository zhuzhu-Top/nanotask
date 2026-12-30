"""Stateless LAN GatewayProvider + lossless NanoTask Provider wire codec."""

from __future__ import annotations

import inspect
import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import httpx

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import DeltaCallback, ProviderError
from nanotask.core.types import (
    ArtifactRefPart,
    ContentPart,
    ImagePart,
    Message,
    ProviderResponse,
    TextPart,
    TokenUsage,
    ToolCall,
    ToolSpec,
)
from nanotask.providers.base import ProviderCapabilities, encode_image_part
from nanotask.providers.transport import HTTPTransport

ReasoningEffort = Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"]


def _encode_part(part: ContentPart) -> dict[str, Any]:
    if isinstance(part, TextPart):
        return {"kind": "text", "text": part.text}
    if isinstance(part, ImagePart):
        mime, data_b64 = encode_image_part(part)
        return {
            "kind": "image",
            "path": part.path,
            "mime_type": mime,
            "summary": part.summary,
            "data_b64": data_b64,
        }
    return {
        "kind": "artifact_ref",
        "artifact_id": part.artifact_id,
        "summary": part.summary,
        "path": part.path,
    }


def _decode_part(raw: Mapping[str, Any]) -> ContentPart:
    kind = raw.get("kind")
    if kind == "text":
        return TextPart(text=str(raw["text"]))
    if kind == "image":
        return ImagePart(
            path=str(raw.get("path", "")),
            mime_type=str(raw.get("mime_type", "image/png")),
            summary=str(raw.get("summary", "")),
            data_b64=str(raw["data_b64"]) if raw.get("data_b64") is not None else None,
        )
    if kind == "artifact_ref":
        return ArtifactRefPart(
            artifact_id=str(raw["artifact_id"]),
            summary=str(raw.get("summary", "")),
            path=str(raw.get("path", "")),
        )
    raise ValueError(f"unsupported wire ContentPart kind: {kind!r}")


def encode_complete_request(
    *,
    model: str,
    system_prompt: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec],
    ephemeral_tail: Sequence[str] = (),
    cache_key: str | None = None,
    reasoning_effort: ReasoningEffort = "off",
) -> dict[str, Any]:
    return {
        "model": model,
        "system_prompt": system_prompt,
        "reasoning_effort": reasoning_effort,
        "cache_key": cache_key,
        "ephemeral_tail": list(ephemeral_tail),
        "messages": [
            {
                "id": m.id,
                "role": m.role,
                "parts": [_encode_part(p) for p in m.parts],
                "tool_calls": [
                    {"id": tc.id, "name": tc.name, "arguments": dict(tc.arguments)}
                    for tc in m.tool_calls
                ],
                "tool_call_id": m.tool_call_id,
                "tool_name": m.tool_name,
                "turn": m.turn,
                "pinned": m.pinned,
                "metadata": dict(m.metadata),
            }
            for m in messages
        ],
        "tools": [
            {
                "name": t.name,
                "description": t.description,
                "parameters": dict(t.parameters),
                "read_only": t.read_only,
                "idempotent": t.idempotent,
                "tags": sorted(t.tags),
            }
            for t in tools
        ],
    }


def decode_complete_request(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw.get("model"), str) or not raw["model"].strip():
        raise ValueError("missing required field: model")
    raw_msgs = raw.get("messages")
    if not isinstance(raw_msgs, list):
        raise ValueError("missing required field: messages")
    raw_tools = raw.get("tools", [])
    if not isinstance(raw_tools, list):
        raise ValueError("invalid field: tools")

    messages: list[Message] = []
    for item in raw_msgs:
        if not isinstance(item, Mapping):
            raise ValueError("message entry must be an object")
        parts = tuple(_decode_part(p) for p in item.get("parts", []) if isinstance(p, Mapping))
        tcs = tuple(
            ToolCall(
                id=str(tc["id"]),
                name=str(tc["name"]),
                arguments=dict(tc.get("arguments") or {}),
            )
            for tc in item.get("tool_calls", [])
            if isinstance(tc, Mapping)
        )
        messages.append(
            Message(
                id=str(item.get("id") or ""),
                role=str(item["role"]),
                parts=parts,
                tool_calls=tcs,
                tool_call_id=str(item["tool_call_id"]) if item.get("tool_call_id") is not None else None,
                tool_name=str(item["tool_name"]) if item.get("tool_name") is not None else None,
                turn=int(item.get("turn", 0)),
                pinned=bool(item.get("pinned", False)),
                metadata=dict(item.get("metadata") or {}),
            )
        )

    tools = tuple(
        ToolSpec(
            name=str(t["name"]),
            description=str(t.get("description", "")),
            parameters=dict(t.get("parameters") or {}),
            read_only=bool(t.get("read_only", False)),
            idempotent=bool(t.get("idempotent", False)),
            tags=frozenset(str(x) for x in t.get("tags", ())),
        )
        for t in raw_tools
        if isinstance(t, Mapping)
    )
    effort = str(raw.get("reasoning_effort") or "off")
    if effort not in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
        raise ValueError(f"unsupported reasoning_effort: {effort!r}")

    tail = tuple(str(x) for x in raw.get("ephemeral_tail", ()))
    ck = raw.get("cache_key")
    return {
        "model": raw["model"].strip(),
        "system_prompt": str(raw.get("system_prompt", "")),
        "messages": tuple(messages),
        "tools": tools,
        "ephemeral_tail": tail,
        "cache_key": str(ck) if isinstance(ck, str) and ck.strip() else None,
        "reasoning_effort": effort,
    }


def encode_provider_response(resp: ProviderResponse) -> dict[str, Any]:
    return {
        "text": resp.text,
        "tool_calls": [
            {"id": tc.id, "name": tc.name, "arguments": dict(tc.arguments)}
            for tc in resp.tool_calls
        ],
        "usage": {
            "input_tokens": resp.usage.input_tokens,
            "output_tokens": resp.usage.output_tokens,
            "cached_tokens": resp.usage.cached_tokens,
            "reasoning_tokens": resp.usage.reasoning_tokens,
        },
        "finish_reason": resp.finish_reason,
        "metadata": dict(resp.metadata),
    }


def decode_provider_response(raw: Mapping[str, Any]) -> ProviderResponse:
    usage_raw = raw.get("usage")
    if not isinstance(usage_raw, Mapping):
        raise ValueError("missing required field: usage")
    tcs = tuple(
        ToolCall(
            id=str(tc["id"]),
            name=str(tc["name"]),
            arguments=dict(tc.get("arguments") or {}),
        )
        for tc in raw.get("tool_calls", [])
        if isinstance(tc, Mapping)
    )
    return ProviderResponse(
        text=str(raw.get("text", "")),
        tool_calls=tcs,
        usage=TokenUsage(
            input_tokens=int(usage_raw.get("input_tokens", 0)),
            output_tokens=int(usage_raw.get("output_tokens", 0)),
            cached_tokens=int(usage_raw.get("cached_tokens", 0)),
            reasoning_tokens=int(usage_raw.get("reasoning_tokens", 0)),
        ),
        finish_reason=str(raw.get("finish_reason", "stop")),
        metadata=dict(raw.get("metadata") or {}),
    )


async def _invoke_cb(cb: DeltaCallback | None, text: str) -> None:
    if cb is None or not text:
        return
    out = cb(text)
    if inspect.isawaitable(out):
        await out


class GatewayProvider:
    """Client Provider connecting to a remote LAN `nanotask gateway` without holding upstream secrets."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        reasoning_effort: ReasoningEffort = "high",
        timeout: float = 120.0,
        stall_timeout: float = 90.0,
        max_retries: int = 4,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        clean_base = base_url.strip().rstrip("/")
        if clean_base.endswith("/v1"):
            clean_base = clean_base[:-3]
        if not clean_base.startswith("http"):
            raise ValueError(f"gateway base_url must start with http:// or https://, got {base_url!r}")
        self.model = model
        self.reasoning_effort: ReasoningEffort = reasoning_effort
        self.configured_key = (api_key or "").strip() or None
        headers = {
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
        }
        if self.configured_key:
            headers["Authorization"] = f"Bearer {self.configured_key}"
        self.transport = HTTPTransport(
            base_url=clean_base,
            headers=headers,
            secrets_to_redact=(self.configured_key,) if self.configured_key else (),
            timeout=timeout,
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )

    async def close(self) -> None:
        await self.transport.close()

    def with_model(self, model: str) -> GatewayProvider:
        target = model.strip()
        if not target or target == self.model:
            return self
        return GatewayProvider(
            base_url=self.transport.base_url,
            model=target,
            api_key=self.configured_key,
            reasoning_effort=self.reasoning_effort,
            stall_timeout=self.transport.stall_timeout,
            max_retries=self.transport.max_retries,
        )

    async def health(self) -> ProviderCapabilities:
        try:
            data = await self.transport.get_json("/v1/models", timeout=15.0)
        except Exception:
            return ProviderCapabilities(healthy=False, models=(), api_surface="gateway")
        raw_list = data.get("data")
        models: list[str] = []
        if isinstance(raw_list, list):
            for entry in raw_list:
                if isinstance(entry, Mapping) and isinstance(entry.get("id"), str):
                    models.append(entry["id"])
        return ProviderCapabilities(
            healthy=len(models) > 0,
            models=tuple(sorted(dict.fromkeys(models))),
            api_surface="gateway",
        )

    async def complete(
        self,
        system_prompt: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        *,
        ephemeral_tail: Sequence[str] = (),
        cache_key: str | None = None,
        on_delta: DeltaCallback | None = None,
        on_thought: DeltaCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> ProviderResponse:
        payload = encode_complete_request(
            model=self.model,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            ephemeral_tail=ephemeral_tail,
            cache_key=cache_key,
            reasoning_effort=self.reasoning_effort,
        )
        box: dict[str, Any] = {"committed": False, "resp": None}

        def reset_attempt() -> None:
            box["committed"] = False
            box["resp"] = None

        async for sse in self.transport.stream_sse(
            "/v1/nanotask/complete",
            payload,
            cancel=cancel,
            is_committed=lambda: bool(box["committed"]),
            on_retry=reset_attempt,
        ):
            data = json.loads(sse.data)
            if sse.event == "delta":
                txt = str(data.get("text", ""))
                if txt:
                    box["committed"] = True
                    await _invoke_cb(on_delta, txt)
            elif sse.event == "thought":
                txt = str(data.get("text", ""))
                if txt:
                    await _invoke_cb(on_thought, txt)
            elif sse.event == "response":
                box["resp"] = decode_provider_response(data)
                box["committed"] = True
            elif sse.event == "error":
                status = data.get("status_code")
                raise ProviderError(
                    str(data.get("message") or "gateway upstream error"),
                    status_code=int(status) if isinstance(status, int) else None,
                    retryable=bool(data.get("retryable", False)),
                )

        final_resp = box["resp"]
        if not isinstance(final_resp, ProviderResponse):
            raise ProviderError("gateway stream closed without a final response", retryable=True)
        return final_resp
