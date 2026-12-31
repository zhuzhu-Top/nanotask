"""Direct native Antigravity (Cloud Code Assist v1internal) streaming LLM provider."""

from __future__ import annotations

import asyncio
import datetime
import inspect
import json
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import httpx

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import DeltaCallback
from nanotask.core.types import (
    ArtifactRefPart,
    ImagePart,
    Message,
    ProviderResponse,
    TextPart,
    TokenUsage,
    ToolCall,
    ToolSpec,
    new_id,
)
from nanotask.platform import SecretStoreError, read_os_generic_credential, run_command
from nanotask.providers.base import (
    ProviderAuthError,
    ProviderCapabilities,
    encode_image_part,
)
from nanotask.providers.model_limits import lookup_model_limits
from nanotask.providers.transport import HTTPTransport

ReasoningEffort = Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"]

DEFAULT_ANTIGRAVITY_BASE_URL = "https://daily-cloudcode-pa.googleapis.com"
DEFAULT_ANTIGRAVITY_PROJECT = "aicode-consumers"
DEFAULT_ANTIGRAVITY_CREDENTIAL_TARGET = "gemini:antigravity-unified"
DEFAULT_ANTIGRAVITY_USER_AGENT = (
    "antigravity/cli/1.6.5 "
    "(aidev_client; os_type=windows; arch=amd64; cl=1054234221; auth_method=consumer)"
)

_UNSUPPORTED_SCHEMA_KEYS = frozenset({
    "$schema",
    "$id",
    "$defs",
    "definitions",
    "additionalProperties",
    "default",
    "title",
    "examples",
    "const",
    "propertyNames",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "pattern",
    "format",
    "uniqueItems",
    "minItems",
    "maxItems",
})
_NON_CHAT_MODEL_PREFIXES = ("tab_", "mquery_", "rev_", "chat_")
_EFFORT_TO_GEMINI_LEVEL: dict[str, str] = {
    "minimal": "LOW",
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
    "xhigh": "HIGH",
    "max": "HIGH",
}


def _parse_iso_expiry(raw: str) -> float:
    cleaned = raw.strip()
    if not cleaned:
        return 0.0
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    # Truncate nanoseconds (>6 fractional digits) for Python fromisoformat compatibility.
    if "." in cleaned:
        head, rest = cleaned.split(".", 1)
        tz_idx = max(rest.find("+"), rest.find("-"))
        if tz_idx > 6:
            cleaned = f"{head}.{rest[:6]}{rest[tz_idx:]}"
        elif tz_idx < 0 and len(rest) > 6:
            cleaned = f"{head}.{rest[:6]}"
    try:
        dt = datetime.datetime.fromisoformat(cleaned)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.UTC)
    return dt.timestamp()


def _find_agy_executable() -> str | None:
    found = shutil.which("agy")
    if found:
        return found
    for candidate in (
        Path.home() / ".gemini" / "bin" / "agy.exe",
        Path.home() / ".gemini" / "bin" / "agy",
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _read_keyring_token(target_name: str) -> tuple[str, float, str]:
    try:
        blob = read_os_generic_credential(target_name)
    except SecretStoreError as exc:
        raise ProviderAuthError(
            f"Failed to read Antigravity credential {target_name!r}: {exc}",
            status_code=401,
        ) from exc
    if not blob:
        raise ProviderAuthError(
            f"Antigravity credential {target_name!r} not found in OS credential store; "
            "sign in first with `agy login`.",
            status_code=401,
        )
    try:
        data = json.loads(blob.decode("utf-8"))
        token_obj = data["token"]
        access_token = str(token_obj["access_token"]).strip()
        expiry_ts = _parse_iso_expiry(str(token_obj.get("expiry") or ""))
        auth_method = str(data.get("auth_method") or "consumer").strip() or "consumer"
    except (UnicodeDecodeError, KeyError, TypeError, ValueError) as exc:
        raise ProviderAuthError(
            f"Malformed Antigravity credential payload in {target_name!r}: {exc}",
            status_code=401,
        ) from exc
    if not access_token:
        raise ProviderAuthError(
            f"Empty access_token in {target_name!r}; sign in with `agy login`.",
            status_code=401,
        )
    return access_token, expiry_ts, auth_method


def _resolve_schema_type(schema: Mapping[str, Any]) -> tuple[str, bool, dict[str, Any] | None]:
    raw_type = schema.get("type")
    nullable = False
    if isinstance(raw_type, list):
        non_null = [t for t in raw_type if isinstance(t, str) and t != "null"]
        nullable = "null" in raw_type
        raw_type = non_null[0] if non_null else "string"
    if raw_type is None and isinstance(schema.get("anyOf"), list):
        variants = [v for v in schema["anyOf"] if isinstance(v, Mapping)]
        non_null_v = [v for v in variants if v.get("type") != "null"]
        if non_null_v:
            merged = _sanitize_gemini_schema(non_null_v[0])
            if len(non_null_v) < len(variants):
                merged["nullable"] = True
            if isinstance(schema.get("description"), str) and "description" not in merged:
                merged["description"] = schema["description"]
            return "", False, merged
    if isinstance(raw_type, str):
        return raw_type.upper(), nullable, None
    if "properties" in schema:
        return "OBJECT", nullable, None
    if "items" in schema:
        return "ARRAY", nullable, None
    return "STRING", nullable, None


def _sanitize_gemini_schema(schema: Any) -> dict[str, Any]:
    """Convert JSON Schema Draft 7+ into the strict subset accepted by Gemini functionDeclarations."""
    if not isinstance(schema, Mapping):
        return {"type": "OBJECT", "properties": {}}
    schema_type, nullable, unwrapped = _resolve_schema_type(schema)
    if unwrapped is not None:
        return unwrapped

    out: dict[str, Any] = {"type": schema_type}
    if nullable:
        out["nullable"] = True
    if isinstance(schema.get("description"), str) and schema["description"]:
        out["description"] = schema["description"]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        out["enum"] = [str(v) for v in schema["enum"] if v is not None]

    if schema_type == "OBJECT":
        props_in = schema.get("properties")
        props_out = (
            {str(k): _sanitize_gemini_schema(v) for k, v in props_in.items()}
            if isinstance(props_in, Mapping)
            else {}
        )
        out["properties"] = props_out
        req = schema.get("required")
        if isinstance(req, list):
            valid_req = [str(r) for r in req if str(r) in props_out]
            if valid_req:
                out["required"] = valid_req
    elif schema_type == "ARRAY":
        items = schema.get("items")
        out["items"] = _sanitize_gemini_schema(items) if isinstance(items, Mapping) else {"type": "STRING"}

    handled = _UNSUPPORTED_SCHEMA_KEYS | {
        "type", "anyOf", "oneOf", "allOf", "properties", "required", "items", "enum", "description",
    }
    for k, v in schema.items():
        if k not in handled and k not in out and isinstance(v, (str, int, float, bool)):
            out[k] = v
    return out


def _thinking_config_for(model: str, effort: ReasoningEffort) -> dict[str, Any] | None:
    low = model.casefold()
    has_effort_suffix = low.endswith(("-low", "-medium", "-high", "-xhigh", "-thinking"))
    if low.startswith("claude-"):
        return {"includeThoughts": True} if (effort != "off" or has_effort_suffix) else None
    if effort in _EFFORT_TO_GEMINI_LEVEL:
        return {"includeThoughts": True, "thinkingLevel": _EFFORT_TO_GEMINI_LEVEL[effort]}
    if has_effort_suffix:
        return {"includeThoughts": True}
    return None


def _parts_from_user_message(msg: Message) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    for part in msg.parts:
        if isinstance(part, TextPart) and part.text:
            parts.append({"text": part.text})
        elif isinstance(part, ImagePart):
            mime, data_b64 = encode_image_part(part)
            parts.append({"inlineData": {"mimeType": mime, "data": data_b64}})
        elif isinstance(part, ArtifactRefPart):
            parts.append({"text": f"[Artifact {part.artifact_id}: {part.summary}]"})
    return parts or [{"text": ""}]


def _parts_from_assistant_message(msg: Message) -> list[dict[str, Any]]:
    saved = msg.metadata.get("antigravity_parts")
    if isinstance(saved, list) and saved:
        args_by_id = {tc.id: dict(tc.arguments) for tc in msg.tool_calls}
        replayed: list[dict[str, Any]] = []
        for raw in saved:
            if not isinstance(raw, Mapping):
                continue
            part = dict(raw)
            fc = part.get("functionCall")
            if isinstance(fc, Mapping) and "args" not in fc:
                cid = str(fc.get("id") or "")
                part["functionCall"] = {**fc, "args": args_by_id.get(cid, {})}
            replayed.append(part)
        if replayed:
            return replayed
    parts: list[dict[str, Any]] = []
    text = msg.plain_text()
    if text:
        parts.append({"text": text})
    for tc in msg.tool_calls:
        parts.append({
            "functionCall": {
                "id": tc.id,
                "name": tc.name,
                "args": dict(tc.arguments),
            }
        })
    return parts or [{"text": ""}]


def _append_content(contents: list[dict[str, Any]], role: str, parts: list[dict[str, Any]]) -> None:
    if not parts:
        return
    if contents and contents[-1]["role"] == role:
        contents[-1]["parts"].extend(parts)
    else:
        contents.append({"role": role, "parts": list(parts)})


def _build_antigravity_payload(
    *,
    model: str,
    project: str,
    reasoning_effort: ReasoningEffort,
    system_prompt: str,
    messages: Sequence[Message],
    tools: Sequence[ToolSpec],
    ephemeral_tail: Sequence[str],
    session_id: str,
    step: int,
) -> dict[str, Any]:
    contents: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "user":
            _append_content(contents, "user", _parts_from_user_message(msg))
        elif msg.role == "assistant":
            _append_content(contents, "model", _parts_from_assistant_message(msg))
        elif msg.role == "tool":
            call_id = str(msg.tool_call_id or msg.metadata.get("call_id") or "")
            tool_name = str(msg.tool_name or msg.metadata.get("tool_name") or "tool")
            fn_resp: dict[str, Any] = {
                "name": tool_name,
                "response": {"result": msg.plain_text()},
            }
            if call_id:
                fn_resp["id"] = call_id
            _append_content(contents, "user", [{"functionResponse": fn_resp}])

    tail_text = "\n\n".join(t.strip() for t in ephemeral_tail if t.strip())
    if tail_text:
        _append_content(contents, "user", [{"text": tail_text}])

    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Continue."}]})

    limits = lookup_model_limits(model)
    gen_cfg: dict[str, Any] = {"maxOutputTokens": limits.max_output_tokens}
    thinking = _thinking_config_for(model, reasoning_effort)
    if thinking is not None:
        gen_cfg["thinkingConfig"] = thinking

    req_inner: dict[str, Any] = {
        "contents": contents,
        "generationConfig": gen_cfg,
        "sessionId": session_id,
    }
    if system_prompt.strip():
        req_inner["systemInstruction"] = {
            "role": "user",
            "parts": [{"text": system_prompt}],
        }
    if tools:
        req_inner["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": spec.name,
                        "description": spec.description,
                        "parameters": _sanitize_gemini_schema(spec.parameters),
                    }
                    for spec in tools
                ]
            }
        ]

    return {
        "project": project,
        "requestId": f"agent/{uuid.uuid4()}/{int(time.time() * 1000)}/{session_id}/{step}",
        "model": model,
        "userAgent": "antigravity",
        "requestType": "agent",
        "request": req_inner,
    }


def _append_raw_part(raw_parts: list[dict[str, Any]], part: Mapping[str, Any]) -> None:
    """Preserve every thoughtSignature/functionCall verbatim while coalescing plain streaming text deltas."""
    copied = dict(part)
    is_plain_text = (
        set(copied.keys()) <= {"text", "thought"}
        and isinstance(copied.get("text"), str)
    )
    if is_plain_text and raw_parts:
        prev = raw_parts[-1]
        if (
            set(prev.keys()) <= {"text", "thought"}
            and isinstance(prev.get("text"), str)
            and bool(prev.get("thought")) == bool(copied.get("thought"))
        ):
            prev["text"] += copied["text"]
            return
    raw_parts.append(copied)


async def _emit_delta(on_delta: DeltaCallback | None, text: str) -> None:
    if on_delta is None or not text:
        return
    res = on_delta(text)
    if inspect.isawaitable(res):
        await res


def _parse_usage_metadata(um: Mapping[str, Any]) -> TokenUsage:
    prompt_tok = int(um.get("promptTokenCount") or 0)
    cached_tok = int(um.get("cachedContentTokenCount") or 0)
    cand_tok = int(um.get("candidatesTokenCount") or 0)
    thought_tok = int(um.get("thoughtsTokenCount") or 0)
    return TokenUsage(
        input_tokens=max(prompt_tok, cached_tok),
        output_tokens=cand_tok + thought_tok,
        cached_tokens=cached_tok,
        reasoning_tokens=thought_tok,
    )


async def _consume_candidate_part(
    raw_part: Mapping[str, Any],
    *,
    raw_parts: list[dict[str, Any]],
    tool_calls: list[ToolCall],
    text_chunks: list[str],
    thought_chunks: list[str],
    on_delta: DeltaCallback | None,
    on_thought: DeltaCallback | None,
) -> None:
    part = dict(raw_part)
    fc = part.get("functionCall")
    if isinstance(fc, Mapping) and isinstance(fc.get("name"), str):
        call_id = str(fc.get("id") or new_id("call"))
        fc_args = fc.get("args")
        args_dict = dict(fc_args) if isinstance(fc_args, Mapping) else {}
        # Omit duplicated `args` in metadata (`Message.tool_calls` already persists full arguments).
        part["functionCall"] = {"id": call_id, "name": fc["name"]}
        tool_calls.append(ToolCall(id=call_id, name=fc["name"], arguments=args_dict))
    _append_raw_part(raw_parts, part)
    txt = part.get("text")
    if isinstance(txt, str) and txt:
        if part.get("thought"):
            thought_chunks.append(txt)
            await _emit_delta(on_thought, txt)
        else:
            text_chunks.append(txt)
            await _emit_delta(on_delta, txt)


class AntigravityProvider:
    """Direct Cloud Code Assist (`daily-cloudcode-pa.googleapis.com`) native streaming Provider."""

    def __init__(
        self,
        *,
        model: str = "gemini-4-neon-high",
        base_url: str = DEFAULT_ANTIGRAVITY_BASE_URL,
        project: str = DEFAULT_ANTIGRAVITY_PROJECT,
        reasoning_effort: ReasoningEffort = "high",
        access_token: str | None = None,
        credential_target: str = DEFAULT_ANTIGRAVITY_CREDENTIAL_TARGET,
        user_agent: str = DEFAULT_ANTIGRAVITY_USER_AGENT,
        timeout: float = 120.0,
        stall_timeout: float = 90.0,
        max_retries: int = 4,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = model
        self.project = project
        self.reasoning_effort: ReasoningEffort = reasoning_effort
        self.credential_target = credential_target
        self.user_agent = user_agent
        self._explicit_token = (access_token or "").strip() or None
        self._cached_token = self._explicit_token or ""
        self._token_expiry = float("inf") if self._explicit_token else 0.0
        self._auth_method = "consumer"
        self._token_lock = asyncio.Lock()
        self._step_counter = 0

        resolved_base = (base_url or DEFAULT_ANTIGRAVITY_BASE_URL).strip()
        if not resolved_base.startswith("http") or resolved_base.endswith("/v1"):
            resolved_base = DEFAULT_ANTIGRAVITY_BASE_URL
        self.transport = HTTPTransport(
            base_url=resolved_base,
            headers={
                "Accept": "text/event-stream",
                "Content-Type": "application/json",
                "User-Agent": user_agent,
                "X-Aicode-Account-Track": self._auth_method,
            },
            secrets_to_redact=(self._cached_token,) if self._cached_token else (),
            timeout=timeout,
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )

    async def close(self) -> None:
        await self.transport.close()

    def with_model(self, model: str) -> AntigravityProvider:
        target = model.strip()
        if not target or target == self.model:
            return self
        return AntigravityProvider(
            model=target,
            base_url=self.transport.base_url,
            project=self.project,
            reasoning_effort=self.reasoning_effort,
            access_token=self._explicit_token,
            credential_target=self.credential_target,
            user_agent=self.user_agent,
            stall_timeout=self.transport.stall_timeout,
            max_retries=self.transport.max_retries,
        )

    async def _ensure_auth_headers(self, *, force_refresh: bool = False) -> None:
        async with self._token_lock:
            now = time.time()
            if self._explicit_token:
                self.transport.headers["Authorization"] = f"Bearer {self._explicit_token}"
                return
            if not force_refresh and self._cached_token and (self._token_expiry == 0.0 or now < self._token_expiry - 90.0):
                self.transport.headers["Authorization"] = f"Bearer {self._cached_token}"
                return

            token, expiry_ts, auth_method = _read_keyring_token(self.credential_target)
            if (force_refresh and token == self._cached_token) or (expiry_ts > 0.0 and now >= expiry_ts - 60.0):
                agy_exe = _find_agy_executable()
                if agy_exe:
                    await run_command(
                        [agy_exe, "usage", "--output-format", "json"],
                        cwd=Path.home(),
                        timeout=25.0,
                    )
                    token, expiry_ts, auth_method = _read_keyring_token(self.credential_target)

            if expiry_ts > 0.0 and time.time() >= expiry_ts:
                raise ProviderAuthError(
                    "Antigravity OAuth token is expired and could not be refreshed; run `agy login`.",
                    status_code=401,
                )
            self._cached_token = token
            self._token_expiry = expiry_ts
            self._auth_method = auth_method
            self.transport.headers["Authorization"] = f"Bearer {token}"
            self.transport.headers["X-Aicode-Account-Track"] = auth_method
            self.transport.redactor = type(self.transport.redactor)(known_secrets=(token,))

    async def health(self) -> ProviderCapabilities:
        try:
            await self._ensure_auth_headers()
            data = await self.transport.post_json(
                "/v1internal:fetchAvailableModels",
                {"project": self.project},
                timeout=15.0,
            )
        except ProviderAuthError:
            if self._explicit_token:
                return ProviderCapabilities(healthy=False, models=(), api_surface="antigravity")
            try:
                await self._ensure_auth_headers(force_refresh=True)
                data = await self.transport.post_json(
                    "/v1internal:fetchAvailableModels",
                    {"project": self.project},
                    timeout=15.0,
                )
            except Exception:
                return ProviderCapabilities(healthy=False, models=(), api_surface="antigravity")
        except Exception:
            return ProviderCapabilities(healthy=False, models=(), api_surface="antigravity")

        raw_models = data.get("models")
        models: list[str] = []
        if isinstance(raw_models, Mapping):
            for mid, meta in raw_models.items():
                if not isinstance(mid, str) or mid.startswith(_NON_CHAT_MODEL_PREFIXES):
                    continue
                if isinstance(meta, Mapping) and not meta.get("displayName"):
                    continue
                models.append(mid)
        models.sort()
        return ProviderCapabilities(
            healthy=len(models) > 0,
            models=tuple(models),
            api_surface="antigravity",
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
        await self._ensure_auth_headers()
        session_id = (
            str(uuid.uuid5(uuid.NAMESPACE_URL, f"nanotask:{cache_key}"))
            if cache_key
            else str(uuid.uuid4())
        )
        self._step_counter += 1
        payload = _build_antigravity_payload(
            model=self.model,
            project=self.project,
            reasoning_effort=self.reasoning_effort,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
            ephemeral_tail=ephemeral_tail,
            session_id=session_id,
            step=self._step_counter,
        )
        try:
            return await self._stream_once(payload, on_delta=on_delta, on_thought=on_thought, cancel=cancel)
        except ProviderAuthError:
            if self._explicit_token:
                raise
            await self._ensure_auth_headers(force_refresh=True)
            return await self._stream_once(payload, on_delta=on_delta, on_thought=on_thought, cancel=cancel)

    async def _stream_once(
        self,
        payload: Mapping[str, Any],
        *,
        on_delta: DeltaCallback | None,
        on_thought: DeltaCallback | None,
        cancel: CancellationToken | None,
    ) -> ProviderResponse:
        text_chunks: list[str] = []
        thought_chunks: list[str] = []
        raw_parts: list[dict[str, Any]] = []
        tool_calls: list[ToolCall] = []
        usage = TokenUsage()
        finish_reason = "stop"

        def reset_attempt() -> None:
            text_chunks.clear()
            thought_chunks.clear()
            raw_parts.clear()
            tool_calls.clear()

        async for sse in self.transport.stream_sse(
            "/v1internal:streamGenerateContent?alt=sse",
            payload,
            cancel=cancel,
            is_committed=lambda: bool(text_chunks or tool_calls),
            on_retry=reset_attempt,
        ):
            try:
                event = json.loads(sse.data)
            except ValueError:
                continue
            resp = event.get("response")
            if not isinstance(resp, Mapping):
                continue

            um = resp.get("usageMetadata")
            if isinstance(um, Mapping):
                usage = _parse_usage_metadata(um)

            candidates = resp.get("candidates")
            if not isinstance(candidates, list):
                continue
            for cand in candidates:
                if not isinstance(cand, Mapping):
                    continue
                if isinstance(cand.get("finishReason"), str) and cand["finishReason"]:
                    finish_reason = cand["finishReason"].casefold()
                content = cand.get("content")
                parts = content.get("parts") if isinstance(content, Mapping) else None
                if not isinstance(parts, list):
                    continue
                for raw_part in parts:
                    if isinstance(raw_part, Mapping):
                        await _consume_candidate_part(
                            raw_part,
                            raw_parts=raw_parts,
                            tool_calls=tool_calls,
                            text_chunks=text_chunks,
                            thought_chunks=thought_chunks,
                            on_delta=on_delta,
                            on_thought=on_thought,
                        )

        metadata: dict[str, Any] = {}
        if thought_chunks:
            metadata["reasoning_summary"] = "".join(thought_chunks)
        if raw_parts:
            metadata["antigravity_parts"] = raw_parts
        return ProviderResponse(
            text="".join(text_chunks),
            tool_calls=tuple(tool_calls),
            usage=usage,
            finish_reason=finish_reason,
            metadata=metadata,
        )
