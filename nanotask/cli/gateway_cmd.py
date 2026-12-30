"""LAN Model Gateway & ACP stdio MCP-Bridge CLI subcommands."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Annotated, cast

import typer

from nanotask.app import McpToolScope
from nanotask.gateway import (
    ClientTokenConfig,
    GatewayConfig,
    GatewayRouter,
    UpstreamConfig,
    create_gateway_app,
    load_gateway_config,
)
from nanotask.server.mcp_bridge import build_bridge_toolkit, serve_mcp_stdio


def gateway_serve(
    config: Annotated[Path | None, typer.Option("--config", "-c", help="Path to gateway.toml / gateway.json")] = None,
    host: Annotated[str | None, typer.Option("--host", help="Bind address (e.g. 0.0.0.0 for LAN)")] = None,
    port: Annotated[int | None, typer.Option("--port", "-p", help="Gateway port (default 8766)")] = None,
    antigravity: Annotated[bool, typer.Option("--antigravity/--no-antigravity", help="Expose local Antigravity OAuth upstream when --config is omitted")] = True,
    openai_url: Annotated[str | None, typer.Option("--openai-url", help="Optional additional OpenAI-compatible upstream URL (e.g. http://127.0.0.1:8765/v1)")] = None,
    client_entry: Annotated[list[str] | None, typer.Option("--client", help="Colleague token in 'user:token' format (repeatable)")] = None,
    admin_token: Annotated[str | None, typer.Option("--admin-token", help="Bearer token for /admin/usage")] = None,
    usage_log: Annotated[Path | None, typer.Option("--usage-log", help="Optional JSONL metadata-only usage log path")] = None,
) -> None:
    """Start the isolated LAN Model Gateway (LLM inference only; zero host file/shell access)."""
    from aiohttp import web

    if config is not None:
        cfg = load_gateway_config(config)
        if host is not None or port is not None:
            cfg = cfg.model_copy(update={
                **({"host": host} if host is not None else {}),
                **({"port": port} if port is not None else {}),
            })
            GatewayConfig.model_validate(cfg.model_dump())
    else:
        upstreams: list[UpstreamConfig] = []
        if antigravity:
            upstreams.append(
                UpstreamConfig(
                    id="antigravity",
                    kind="antigravity",
                    models=["gemini-*", "claude-*"],
                )
            )
        if openai_url:
            upstreams.append(
                UpstreamConfig(
                    id="openai",
                    kind="openai",
                    base_url=openai_url,
                    models=["*"],
                )
            )
        if not upstreams:
            raise typer.BadParameter("configure at least one upstream via --config, --antigravity, or --openai-url")
        clients: list[ClientTokenConfig] = []
        for entry in client_entry or ():
            user, sep, tok = entry.partition(":")
            if not sep or not user.strip() or not tok.strip():
                raise typer.BadParameter(f"invalid --client {entry!r}; expected 'user:token'")
            clients.append(ClientTokenConfig(user=user.strip(), token=tok.strip()))
        cfg = GatewayConfig(
            host=host or "127.0.0.1",
            port=port or 8766,
            admin_token=admin_token or "",
            usage_log_path=str(usage_log) if usage_log else "",
            upstreams=upstreams,
            clients=clients,
        )

    router = GatewayRouter(cfg)
    gw_app = create_gateway_app(router)
    typer.echo(
        f"NanoTask Model Gateway: http://{cfg.host}:{cfg.port}/ "
        f"(upstreams={[u.id for u in cfg.upstreams]}, clients={len(cfg.clients)})"
    )
    web.run_app(gw_app, host=cfg.host, port=cfg.port, print=None)


def mcp_bridge(
    workspace: Annotated[Path, typer.Option("--workspace", "-w")] = Path("."),
    scope: Annotated[str, typer.Option("--scope", help="remote_and_selfdev | all")] = "remote_and_selfdev",
    read_only: Annotated[bool, typer.Option("--read-only")] = False,
    db_path: Annotated[Path | None, typer.Option("--db")] = None,
    hosts_json: Annotated[str, typer.Option("--hosts-json")] = "",
    hub_url: Annotated[str, typer.Option("--hub-url")] = "",
    deny_tool: Annotated[list[str] | None, typer.Option("--deny-tool")] = None,
    redact_secrets: Annotated[bool, typer.Option("--redact-secrets/--no-redact-secrets")] = True,
    self_dev: Annotated[bool, typer.Option("--self-dev/--no-self-dev")] = True,
) -> None:
    """Run NanoTask stdio MCP bridge for ACP agents (exposes SSH/SelfDev/Pack tools)."""
    if scope not in {"remote_and_selfdev", "all"}:
        raise typer.BadParameter(f"invalid bridge scope: {scope!r}")
    hub_token = os.environ.get("NANOTASK_HUB_TOKEN", "")

    async def _serve() -> None:
        toolkit = await build_bridge_toolkit(
            workspace=workspace,
            scope=cast(McpToolScope, scope),
            read_only=read_only,
            db_path=db_path,
            hosts_json=hosts_json,
            deny_tools=tuple(deny_tool or ()),
            redact_secrets=redact_secrets,
            self_dev_enabled=self_dev,
            hub_url=hub_url,
            hub_token=hub_token,
        )
        await serve_mcp_stdio(toolkit)

    asyncio.run(_serve())
