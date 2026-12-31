"""Multi-upstream LAN model router with per-colleague auth, allowlists, concurrency/RPM limits, and usage audit."""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import hmac
import json
import time
from collections import deque
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import DeltaCallback, Provider
from nanotask.core.types import Message, ProviderResponse, ToolSpec, utc_now_iso
from nanotask.gateway.config import (
    ClientTokenConfig,
    GatewayConfig,
    UpstreamConfig,
    resolve_secret_value,
)
from nanotask.providers import ReasoningEffort, create_provider


class GatewayAuthError(PermissionError):
    """Raised on missing or invalid Bearer token (HTTP 401)."""


class GatewayForbiddenError(PermissionError):
    """Raised when a client token is not allowed to access the requested model (HTTP 403)."""


class GatewayRateLimitError(RuntimeError):
    """Raised when a client exceeds concurrency or RPM quota (HTTP 429)."""


class GatewayModelNotFoundError(LookupError):
    """Raised when no configured upstream matches the requested model (HTTP 404)."""


@dataclass(slots=True)
class _ResolvedClient:
    config: ClientTokenConfig
    resolved_token: str
    semaphore: asyncio.Semaphore
    rpm_window: deque[float] = field(default_factory=deque)


@dataclass(slots=True)
class _ResolvedUpstream:
    config: UpstreamConfig
    resolved_key: str | None
    probe_provider: Provider


@dataclass(slots=True)
class _UserUsageStats:
    requests: int = 0
    errors: int = 0
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_latency_ms: int = 0


class GatewayRouter:
    """Stateless multi-tenant LLM router isolating host credentials and colleague cache keys."""

    def __init__(
        self,
        config: GatewayConfig,
        *,
        provider_overrides: dict[str, Provider] | None = None,
    ) -> None:
        self.config = config
        self.admin_token = resolve_secret_value(config.admin_token, field_name="admin_token")
        self._usage_log_path = Path(config.usage_log_path).expanduser() if config.usage_log_path.strip() else None
        self._overrides = dict(provider_overrides or {})

        self._clients: list[_ResolvedClient] = []
        for cl in config.clients:
            tok = resolve_secret_value(cl.token, field_name=f"clients[{cl.user}].token")
            if not tok:
                raise ValueError(f"client {cl.user!r} resolved to empty token")
            self._clients.append(
                _ResolvedClient(
                    config=cl,
                    resolved_token=tok,
                    semaphore=asyncio.Semaphore(cl.max_concurrent),
                )
            )

        self._upstreams: list[_ResolvedUpstream] = []
        for up in config.upstreams:
            key = resolve_secret_value(up.api_key, field_name=f"upstreams[{up.id}].api_key") or None
            if up.id in self._overrides:
                prov = self._overrides[up.id]
            else:
                prov = create_provider(
                    kind=up.kind,
                    model="",
                    base_url=up.base_url,
                    api_key=key,
                    api_surface=up.api_surface,
                    reasoning_effort="off",
                    timeout=up.timeout,
                    stall_timeout=up.stall_timeout,
                    max_retries=up.max_retries,
                )
            self._upstreams.append(_ResolvedUpstream(config=up, resolved_key=key, probe_provider=prov))

        self._model_cache: tuple[float, list[tuple[str, str]]] = (0.0, [])
        self._model_lock = asyncio.Lock()
        self._usage: dict[str, _UserUsageStats] = {}

    def authenticate(self, bearer_token: str) -> ClientTokenConfig:
        if not self._clients:
            return ClientTokenConfig(user="local-anonymous", token="loopback", allowed_models=["*"])
        clean = bearer_token.strip()
        if not clean:
            raise GatewayAuthError("missing Bearer token")
        for item in self._clients:
            if hmac.compare_digest(clean, item.resolved_token):
                return item.config
        raise GatewayAuthError("invalid Bearer token")

    def _find_client_state(self, user: str) -> _ResolvedClient | None:
        for item in self._clients:
            if item.config.user == user:
                return item
        return None

    def _match_upstream(self, model: str) -> _ResolvedUpstream:
        for up in self._upstreams:
            if any(fnmatch.fnmatchcase(model, pat) for pat in up.config.models):
                return up
        raise GatewayModelNotFoundError(f"no gateway upstream configured for model {model!r}")

    @staticmethod
    def _is_model_allowed(client: ClientTokenConfig, model: str) -> bool:
        return any(fnmatch.fnmatchcase(model, pat) for pat in client.allowed_models)

    async def list_models_for(self, client: ClientTokenConfig, *, force_refresh: bool = False) -> list[dict[str, str]]:
        now = time.monotonic()
        cached_at, entries = self._model_cache
        if force_refresh or not entries or (now - cached_at) > 60.0:
            async with self._model_lock:
                cached_at, entries = self._model_cache
                if force_refresh or not entries or (time.monotonic() - cached_at) > 60.0:
                    discovered: list[tuple[str, str]] = []
                    seen: set[str] = set()
                    for up in self._upstreams:
                        health_fn = getattr(up.probe_provider, "health", None)
                        if not callable(health_fn):
                            continue
                        try:
                            cap = await health_fn()
                        except Exception:
                            continue
                        for mid in cap.models:
                            if mid in seen:
                                continue
                            if any(fnmatch.fnmatchcase(mid, pat) for pat in up.config.models):
                                seen.add(mid)
                                discovered.append((mid, up.config.id))
                    discovered.sort(key=lambda pair: pair[0])
                    entries = discovered
                    self._model_cache = (time.monotonic(), entries)
        return [
            {"id": mid, "object": "model", "owned_by": up_id}
            for mid, up_id in entries
            if self._is_model_allowed(client, mid)
        ]

    @contextlib.asynccontextmanager
    async def _acquire_client_slot(self, client: ClientTokenConfig) -> AsyncIterator[None]:
        state = self._find_client_state(client.user)
        if state is None:
            yield
            return
        now = time.monotonic()
        while state.rpm_window and now - state.rpm_window[0] >= 60.0:
            state.rpm_window.popleft()
        if len(state.rpm_window) >= state.config.rpm:
            raise GatewayRateLimitError(f"rate limit exceeded ({state.config.rpm} requests/min) for user {client.user!r}")
        if state.semaphore.locked():
            raise GatewayRateLimitError(
                f"max concurrent requests ({state.config.max_concurrent}) reached for user {client.user!r}"
            )
        await state.semaphore.acquire()
        state.rpm_window.append(time.monotonic())
        try:
            yield
        finally:
            state.semaphore.release()

    def _spawn_request_provider(
        self, upstream: _ResolvedUpstream, *, model: str, reasoning_effort: ReasoningEffort
    ) -> tuple[Provider, bool]:
        """Return (provider, should_close) isolated per request so concurrent users never race on model/effort."""
        if upstream.config.id in self._overrides:
            override = self._overrides[upstream.config.id]
            with_model = getattr(override, "with_model", None)
            if callable(with_model):
                cloned: Provider = with_model(model)
                if hasattr(cloned, "reasoning_effort"):
                    cloned.reasoning_effort = reasoning_effort
                return cloned, cloned is not override
            return override, False
        transport = getattr(upstream.probe_provider, "transport", None)
        shared_fn = getattr(transport, "shared_client", None)
        shared_client = shared_fn() if callable(shared_fn) else None
        prov = create_provider(
            kind=upstream.config.kind,
            model=model,
            base_url=upstream.config.base_url,
            api_key=upstream.resolved_key,
            api_surface=upstream.config.api_surface,
            reasoning_effort=reasoning_effort,
            timeout=upstream.config.timeout,
            stall_timeout=upstream.config.stall_timeout,
            max_retries=upstream.config.max_retries,
            client=shared_client,
        )
        return prov, shared_client is None

    async def complete_for(
        self,
        client: ClientTokenConfig,
        *,
        model: str,
        system_prompt: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        ephemeral_tail: Sequence[str] = (),
        cache_key: str | None = None,
        reasoning_effort: ReasoningEffort = "off",
        on_delta: DeltaCallback | None = None,
        on_thought: DeltaCallback | None = None,
        cancel: CancellationToken | None = None,
    ) -> ProviderResponse:
        if not self._is_model_allowed(client, model):
            raise GatewayForbiddenError(f"user {client.user!r} is not allowed to use model {model!r}")
        upstream = self._match_upstream(model)
        # Tenant-isolated prompt cache namespace so colleagues never share/collide sessions.
        isolated_cache_key = f"gw:{client.user}:{cache_key}" if cache_key else None

        started = time.monotonic()
        status = "ok"
        resp: ProviderResponse | None = None
        async with self._acquire_client_slot(client):
            prov, should_close = self._spawn_request_provider(
                upstream, model=model, reasoning_effort=reasoning_effort
            )
            try:
                resp = await prov.complete(
                    system_prompt,
                    messages,
                    tools,
                    ephemeral_tail=ephemeral_tail,
                    cache_key=isolated_cache_key,
                    on_delta=on_delta,
                    on_thought=on_thought,
                    cancel=cancel,
                )
                return resp
            except Exception as exc:
                status = type(exc).__name__
                raise
            finally:
                latency_ms = int((time.monotonic() - started) * 1000)
                self._record_usage(client.user, model, upstream.config.id, resp, latency_ms, status)
                if should_close:
                    await prov.close()

    def _record_usage(
        self,
        user: str,
        model: str,
        upstream_id: str,
        resp: ProviderResponse | None,
        latency_ms: int,
        status: str,
    ) -> None:
        st = self._usage.setdefault(user, _UserUsageStats())
        st.requests += 1
        st.total_latency_ms += latency_ms
        if status != "ok":
            st.errors += 1
        if resp is not None:
            st.input_tokens += resp.usage.input_tokens
            st.cached_tokens += resp.usage.cached_tokens
            st.output_tokens += resp.usage.output_tokens
            st.reasoning_tokens += resp.usage.reasoning_tokens
        if self._usage_log_path is not None:
            entry = {
                "ts": utc_now_iso(),
                "user": user,
                "model": model,
                "upstream": upstream_id,
                "status": status,
                "latency_ms": latency_ms,
                "input_tokens": resp.usage.input_tokens if resp else 0,
                "cached_tokens": resp.usage.cached_tokens if resp else 0,
                "output_tokens": resp.usage.output_tokens if resp else 0,
                "reasoning_tokens": resp.usage.reasoning_tokens if resp else 0,
            }
            self._usage_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._usage_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def usage_summary(self) -> dict[str, Any]:
        return {
            "upstreams": [u.config.id for u in self._upstreams],
            "users": {
                user: {
                    "requests": st.requests,
                    "errors": st.errors,
                    "input_tokens": st.input_tokens,
                    "cached_tokens": st.cached_tokens,
                    "output_tokens": st.output_tokens,
                    "reasoning_tokens": st.reasoning_tokens,
                    "total_latency_ms": st.total_latency_ms,
                }
                for user, st in sorted(self._usage.items())
            },
        }

    async def close(self) -> None:
        for up in self._upstreams:
            if up.config.id not in self._overrides:
                await up.probe_provider.close()
