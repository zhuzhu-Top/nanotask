"""Single canonical Provider factory and health-prober shared by CLI, Hub, and Gateway."""

from __future__ import annotations

from typing import Literal

import httpx

from nanotask.core.protocols import Provider
from nanotask.providers.anthropic import AnthropicProvider
from nanotask.providers.antigravity import (
    DEFAULT_ANTIGRAVITY_BASE_URL,
    AntigravityProvider,
)
from nanotask.providers.base import ProviderCapabilities
from nanotask.providers.gateway import GatewayProvider
from nanotask.providers.openai import OpenAIProvider

ProviderKind = Literal["openai", "anthropic", "antigravity", "gateway"]
ApiSurface = Literal["responses", "chat"]
ReasoningEffort = Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"]


def create_provider(
    *,
    kind: ProviderKind,
    model: str,
    base_url: str = "",
    api_key: str | None = None,
    api_surface: ApiSurface = "responses",
    reasoning_effort: ReasoningEffort = "off",
    timeout: float = 60.0,
    stall_timeout: float = 90.0,
    max_retries: int = 4,
    client: httpx.AsyncClient | None = None,
) -> Provider:
    """Instantiate the exact Provider implementation for `kind` (strict fail-fast on unknown kind)."""
    if kind == "openai":
        return OpenAIProvider(
            base_url=base_url or "http://127.0.0.1:8765/v1",
            model=model,
            api_key=api_key,
            api_surface=api_surface,
            reasoning_effort=reasoning_effort,
            timeout=timeout,
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )
    if kind == "anthropic":
        return AnthropicProvider(
            api_key=api_key or "",
            model=model,
            base_url=base_url or "https://api.anthropic.com/v1",
            timeout=timeout,
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )
    if kind == "antigravity":
        return AntigravityProvider(
            model=model,
            base_url=base_url or DEFAULT_ANTIGRAVITY_BASE_URL,
            access_token=api_key,
            reasoning_effort=reasoning_effort,
            timeout=max(timeout, 120.0),
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )
    if kind == "gateway":
        return GatewayProvider(
            base_url=base_url,
            model=model,
            api_key=api_key,
            reasoning_effort=reasoning_effort,
            timeout=max(timeout, 120.0),
            stall_timeout=stall_timeout,
            max_retries=max_retries,
            client=client,
        )
    raise ValueError(f"unsupported provider kind: {kind!r}")


def detect_provider_kind(provider: Provider) -> ProviderKind:
    if isinstance(provider, AnthropicProvider):
        return "anthropic"
    if isinstance(provider, AntigravityProvider):
        return "antigravity"
    if isinstance(provider, GatewayProvider):
        return "gateway"
    return "openai"


async def probe_provider(
    *,
    kind: ProviderKind,
    model: str,
    base_url: str,
    api_key: str | None = None,
    api_surface: ApiSurface = "responses",
    reasoning_effort: ReasoningEffort = "off",
) -> tuple[ProviderCapabilities, str]:
    """Probe provider connectivity and discover models; returns (capabilities, error_message)."""
    if kind == "anthropic":
        ok = bool(api_key)
        return (
            ProviderCapabilities(healthy=ok, models=(), api_surface="anthropic"),
            "" if ok else "Anthropic API key required",
        )
    try:
        probe = create_provider(
            kind=kind,
            model=model,
            base_url=base_url,
            api_key=api_key,
            api_surface=api_surface,
            reasoning_effort=reasoning_effort,
        )
    except ValueError as exc:
        return ProviderCapabilities(healthy=False, models=(), api_surface=kind), str(exc)

    try:
        health_fn = getattr(probe, "health", None)
        if not callable(health_fn):
            return ProviderCapabilities(healthy=False, models=(), api_surface=kind), "Provider has no health check"
        cap: ProviderCapabilities = await health_fn()
        if cap.healthy:
            return cap, ""
        if kind == "antigravity":
            return cap, "Antigravity OAuth token missing/expired; run `agy login`"
        if kind == "gateway":
            return cap, f"Cannot reach NanoTask Gateway at {base_url} (check URL and Bearer token)"
        return cap, f"Cannot reach {base_url}/models"
    except Exception as exc:
        return ProviderCapabilities(healthy=False, models=(), api_surface=kind), str(exc)
    finally:
        await probe.close()
