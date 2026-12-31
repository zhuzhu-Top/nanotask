"""Stateless Cloud Code Assist (Antigravity v1internal) wire encoding and SSE response helpers."""

from __future__ import annotations

import inspect
import time
import uuid
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from nanotask.core.protocols import DeltaCallback, ProviderError
from nanotask.core.types import (
    ArtifactRefPart,
    ImagePart,
    Message,
    TextPart,
    TokenUsage,
    ToolCall,
    ToolSpec,
    new_id,
)
from nanotask.providers.base import encode_image_part
from nanotask.providers.model_limits import lookup_model_limits

ReasoningEffort = Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"]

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
_BLOCKED_FINISH_REASONS = frozenset({
    "safety",
    "recitation",
    "blocklist",
    "prohibited_content",
    "spii",
    "image_safety",
    "malformed_function_call",
})
_EFFORT_TO_GEMINI_LEVEL: dict[str, str] = {
    "minimal": "LOW",
    "low": "LOW",
    "medium": "MEDIUM",
    "high": "HIGH",
    "xhigh": "HIGH",
    "max": "HIGH",
}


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
            merged = sanitize_gemini_schema(non_null_v[0])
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


def sanitize_gemini_schema(schema: Any) -> dict[str, Any]:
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
            {str(k): sanitize_gemini_schema(v) for k, v in props_in.items()}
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
        out["items"] = sanitize_gemini_schema(items) if isinstance(items, Mapping) else {"type": "STRING"}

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


def build_antigravity_payload(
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
                        "parameters": sanitize_gemini_schema(spec.parameters),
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


def parse_usage_metadata(um: Mapping[str, Any]) -> TokenUsage:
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


async def consume_candidate_part(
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


def format_safety_ratings(ratings: Any) -> str:
    if not isinstance(ratings, list):
        return ""
    items: list[str] = []
    for r in ratings:
        if not isinstance(r, Mapping):
            continue
        cat = str(r.get("category") or "").removeprefix("HARM_CATEGORY_")
        prob = str(r.get("probability") or "")
        blocked = bool(r.get("blocked"))
        if blocked or (prob and prob not in {"NEGLIGIBLE", "LOW"}):
            items.append(f"{cat}={prob}{'(blocked)' if blocked else ''}")
    return ", ".join(items)


def raise_if_prompt_blocked(resp: Mapping[str, Any]) -> None:
    prompt_fb = resp.get("promptFeedback")
    if not isinstance(prompt_fb, Mapping) or not prompt_fb.get("blockReason"):
        return
    reason = str(prompt_fb.get("blockReason"))
    msg = str(prompt_fb.get("blockReasonMessage") or "").strip()
    ratings = format_safety_ratings(prompt_fb.get("safetyRatings"))
    detail = ", ".join(p for p in (ratings, msg) if p)
    raise ProviderError(
        f"Antigravity prompt blocked ({reason})" + (f": {detail}" if detail else ""),
        retryable=False,
    )


def raise_if_empty_or_blocked(
    finish_reason: str,
    safety_summary: str,
    finish_message: str,
    *,
    has_output: bool,
) -> None:
    if finish_reason in _BLOCKED_FINISH_REASONS:
        detail_parts = [f"finish_reason={finish_reason}"]
        if safety_summary:
            detail_parts.append(f"ratings=[{safety_summary}]")
        if finish_message:
            detail_parts.append(f"message={finish_message}")
        raise ProviderError(f"Antigravity blocked response ({', '.join(detail_parts)})", retryable=False)
    if not has_output:
        raise ProviderError(f"Antigravity returned empty response (finish_reason={finish_reason})", retryable=False)


def extract_candidate_meta(
    cand: Mapping[str, Any],
    finish_reason: str,
    finish_message: str,
    safety_summary: str,
) -> tuple[str, str, str]:
    if isinstance(cand.get("finishReason"), str) and cand["finishReason"]:
        finish_reason = cand["finishReason"].casefold()
    if isinstance(cand.get("finishMessage"), str) and cand["finishMessage"].strip():
        finish_message = cand["finishMessage"].strip()
    cand_safety = format_safety_ratings(cand.get("safetyRatings"))
    return finish_reason, finish_message, cand_safety or safety_summary
