"""WebUI-managed lifecycle controller for the isolated LAN NanoTask Model Gateway."""

from __future__ import annotations

import contextlib
import re
import secrets
import socket
from typing import Any

from aiohttp import web

from nanotask.gateway import (
    ClientTokenConfig,
    GatewayConfig,
    GatewayRouter,
    UpstreamConfig,
    create_gateway_app,
)
from nanotask.server.protocol import GatewayClientView, SettingsView

_SAFE_USER_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def detect_lan_ipv4_urls(port: int) -> list[str]:
    """Return reachable local LAN IPv4 URLs for sharing with colleagues (never fails)."""
    ips: list[str] = []
    with contextlib.suppress(OSError):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            primary = sock.getsockname()[0]
            if primary and not primary.startswith(("127.", "169.254.")):
                ips.append(primary)
    with contextlib.suppress(OSError):
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            if ip and not ip.startswith(("127.", "169.254.")) and ip not in ips:
                ips.append(ip)
    return [f"http://{ip}:{port}" for ip in ips] or [f"http://127.0.0.1:{port}"]


def generate_client_token(user: str) -> str:
    slug = _SAFE_USER_RE.sub("_", user.strip().lower()).strip("_")[:20] or "user"
    return f"nt_sk_{slug}_{secrets.token_hex(12)}"


class EmbeddedGatewayController:
    """Starts/stops an isolated aiohttp Model Gateway listener controlled from the NanoTask WebUI."""

    def __init__(self) -> None:
        self._runner: web.AppRunner | None = None
        self._router: GatewayRouter | None = None
        self._bound_addr: tuple[str, int] | None = None

    @property
    def is_running(self) -> bool:
        return self._runner is not None and self._router is not None

    def refresh_lan_urls(self, settings: SettingsView) -> None:
        settings.gateway.lan_urls = detect_lan_ipv4_urls(settings.gateway.port)

    def sync_usage(self, settings: SettingsView) -> None:
        if self._router is None:
            return
        users = self._router.usage_summary().get("users", {})
        for cl in settings.gateway.clients:
            st = users.get(cl.user)
            if isinstance(st, dict):
                cl.requests = int(st.get("requests", 0))
                cl.input_tokens = int(st.get("input_tokens", 0))
                cl.cached_tokens = int(st.get("cached_tokens", 0))
                cl.output_tokens = int(st.get("output_tokens", 0))

    async def sync(self, settings: SettingsView, *, provider_key: str | None) -> None:
        gw = settings.gateway
        self.refresh_lan_urls(settings)
        if not gw.enabled:
            await self.close()
            gw.running = False
            gw.last_error = ""
            return

        upstreams: list[UpstreamConfig] = []
        if gw.expose_antigravity:
            upstreams.append(
                UpstreamConfig(
                    id="antigravity",
                    kind="antigravity",
                    models=["gemini-*", "claude-*"],
                )
            )
        prov = settings.provider
        if gw.expose_current_provider and (prov.kind == "openai" or prov.kind == "anthropic"):
            upstreams.append(
                UpstreamConfig(
                    id=f"provider-{prov.kind}",
                    kind=prov.kind,
                    base_url=prov.base_url,
                    api_key=provider_key or "",
                    api_surface=prov.api_surface,
                    models=["*"],
                )
            )
        if not upstreams:
            await self.close()
            gw.running = False
            gw.enabled = False
            gw.last_error = "请至少启用一个可共享的模型上游（如 Antigravity OAuth 或当前 Provider）"
            return

        clients = [
            ClientTokenConfig(
                user=c.user,
                token=c.token,
                allowed_models=list(c.allowed_models or ["*"]),
                max_concurrent=max(1, c.max_concurrent),
                rpm=max(1, c.rpm),
            )
            for c in gw.clients
        ]

        try:
            cfg = GatewayConfig(
                host=gw.bind_host.strip() or "0.0.0.0",
                port=int(gw.port),
                upstreams=upstreams,
                clients=clients,
            )
        except Exception as exc:
            await self.close()
            gw.running = False
            gw.enabled = False
            gw.last_error = (
                "请先至少生成 1 个同事访问 Token，再开启内网共享"
                if "non-loopback host" in str(exc)
                else str(exc)
            )
            return

        # Restart listener cleanly so updated upstreams/tokens/port take effect immediately.
        await self.close()
        router = GatewayRouter(cfg)
        app = create_gateway_app(router)
        runner = web.AppRunner(app, shutdown_timeout=2.0)
        try:
            await runner.setup()
            site = web.TCPSite(runner, host=cfg.host, port=cfg.port)
            await site.start()
        except Exception as exc:
            with contextlib.suppress(Exception):
                await runner.cleanup()
            gw.running = False
            gw.enabled = False
            gw.last_error = f"无法监听 {cfg.host}:{cfg.port}: {exc}"
            return

        self._runner = runner
        self._router = router
        self._bound_addr = (cfg.host, cfg.port)
        gw.running = True
        gw.last_error = ""

    async def close(self) -> None:
        runner, self._runner = self._runner, None
        self._router = None
        self._bound_addr = None
        if runner is not None:
            with contextlib.suppress(Exception):
                await runner.cleanup()


def apply_gateway_update(settings: SettingsView, payload: dict[str, Any]) -> None:
    gw = settings.gateway
    if "enabled" in payload:
        gw.enabled = bool(payload["enabled"])
    if "bind_host" in payload and str(payload["bind_host"]).strip():
        gw.bind_host = str(payload["bind_host"]).strip()
    if "port" in payload:
        port = int(payload["port"])
        if not 1 <= port <= 65535:
            raise ValueError(f"invalid gateway port: {port}")
        gw.port = port
    if "expose_antigravity" in payload:
        gw.expose_antigravity = bool(payload["expose_antigravity"])
    if "expose_current_provider" in payload:
        gw.expose_current_provider = bool(payload["expose_current_provider"])


def upsert_gateway_client(settings: SettingsView, payload: dict[str, Any]) -> GatewayClientView:
    gw = settings.gateway
    user = str(payload.get("user", "")).strip()
    if not user:
        raise ValueError("colleague user name is required")
    raw_models = payload.get("allowed_models")
    if isinstance(raw_models, list):
        allowed = [str(m).strip() for m in raw_models if str(m).strip()] or ["*"]
    elif isinstance(raw_models, str) and raw_models.strip():
        allowed = [m.strip() for m in raw_models.split(",") if m.strip()] or ["*"]
    else:
        allowed = ["*"]
    max_conc = max(1, int(payload.get("max_concurrent") or 3))
    rpm = max(1, int(payload.get("rpm") or 60))
    custom_tok = str(payload.get("token", "")).strip()
    existing = next((c for c in gw.clients if c.user == user), None)
    token = custom_tok or (existing.token if existing is not None else generate_client_token(user))
    item = GatewayClientView(
        user=user,
        token=token,
        allowed_models=allowed,
        max_concurrent=max_conc,
        rpm=rpm,
        requests=existing.requests if existing else 0,
        input_tokens=existing.input_tokens if existing else 0,
        cached_tokens=existing.cached_tokens if existing else 0,
        output_tokens=existing.output_tokens if existing else 0,
    )
    gw.clients = [c for c in gw.clients if c.user != user] + [item]
    return item
