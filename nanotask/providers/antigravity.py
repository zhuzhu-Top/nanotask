"""Direct native Antigravity (Cloud Code Assist v1internal) streaming LLM provider."""

from __future__ import annotations

import asyncio
import datetime
import json
import shutil
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import DeltaCallback
from nanotask.core.types import Message, ProviderResponse, TokenUsage, ToolCall, ToolSpec
from nanotask.platform import SecretStoreError, read_os_generic_credential, run_command
from nanotask.providers.antigravity_wire import (
    ReasoningEffort,
    build_antigravity_payload,
    consume_candidate_part,
    extract_candidate_meta,
    parse_usage_metadata,
    raise_if_empty_or_blocked,
    raise_if_prompt_blocked,
)
from nanotask.providers.base import ProviderAuthError, ProviderCapabilities
from nanotask.providers.transport import HTTPTransport

DEFAULT_ANTIGRAVITY_BASE_URL = "https://daily-cloudcode-pa.googleapis.com"
DEFAULT_ANTIGRAVITY_PROJECT = "aicode-consumers"
DEFAULT_ANTIGRAVITY_CREDENTIAL_TARGET = "gemini:antigravity-unified"
DEFAULT_ANTIGRAVITY_USER_AGENT = (
    "antigravity/cli/1.6.5 "
    "(aidev_client; os_type=windows; arch=amd64; cl=1054234221; auth_method=consumer)"
)

_NON_CHAT_MODEL_PREFIXES = ("tab_", "mquery_", "rev_", "chat_")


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
        payload = build_antigravity_payload(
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
        finish_message = ""
        safety_summary = ""

        def reset_attempt() -> None:
            nonlocal finish_reason, finish_message, safety_summary
            text_chunks.clear()
            thought_chunks.clear()
            raw_parts.clear()
            tool_calls.clear()
            finish_reason = "stop"
            finish_message = ""
            safety_summary = ""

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
            raise_if_prompt_blocked(resp)

            um = resp.get("usageMetadata")
            if isinstance(um, Mapping):
                usage = parse_usage_metadata(um)

            candidates = resp.get("candidates")
            if not isinstance(candidates, list):
                continue
            for cand in candidates:
                if not isinstance(cand, Mapping):
                    continue
                finish_reason, finish_message, safety_summary = extract_candidate_meta(
                    cand, finish_reason, finish_message, safety_summary
                )
                content = cand.get("content")
                parts = content.get("parts") if isinstance(content, Mapping) else None
                if not isinstance(parts, list):
                    continue
                for raw_part in parts:
                    if isinstance(raw_part, Mapping):
                        await consume_candidate_part(
                            raw_part,
                            raw_parts=raw_parts,
                            tool_calls=tool_calls,
                            text_chunks=text_chunks,
                            thought_chunks=thought_chunks,
                            on_delta=on_delta,
                            on_thought=on_thought,
                        )

        raise_if_empty_or_blocked(
            finish_reason,
            safety_summary,
            finish_message,
            has_output=bool(text_chunks or tool_calls),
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
