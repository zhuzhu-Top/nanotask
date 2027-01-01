"""Settings, Gateway, MCP, and Skills command handlers for ControlPlaneHub."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from nanotask.acp.pool import resolve_acp_command
from nanotask.providers import infer_api_surface
from nanotask.server.capabilities_ops import (
    parse_mcp_json_import,
    rebuild_mcp_gateway,
    refresh_skills_view,
    sync_mcp_health,
    to_mcp_spec,
)
from nanotask.server.gateway_ops import apply_gateway_update, upsert_gateway_client
from nanotask.server.protocol import MCPServerView
from nanotask.server.provider_ops import (
    apply_acp_payload,
    probe_acp_into,
    refresh_acp_quota_into,
    test_provider_into,
)

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub


async def handle_settings_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.settings.test_provider":
        result = await test_provider_into(
            hub._settings, configured_key=hub._provider_key, payload=p
        )
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return result
    if kind == "cmd.settings.test_acp":
        ws = hub.hosts.get_config("local").workspace
        result = await probe_acp_into(hub.acp_pool, hub._settings.acp, workspace=ws, payload=p)
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return result
    if kind == "cmd.settings.update":
        return await update_settings_command(hub, p)
    raise ValueError(f"unsupported settings command: {kind}")


async def refresh_acp_quota_command(hub: ControlPlaneHub) -> dict[str, Any]:
    acp = hub._settings.acp
    ws = hub.hosts.get_config("local").workspace
    resolved_cmd = resolve_acp_command(acp.profile, acp.command)
    await refresh_acp_quota_into(acp, command=resolved_cmd, env={}, cwd=ws)
    hub.projection.set_settings(hub._settings)
    await hub._broadcast_snapshot()
    return {
        "ok": not acp.last_error,
        "quota_summary": acp.quota_summary,
        "buckets": [b.model_dump(mode="json") for b in acp.quota_buckets],
        "error": acp.last_error,
    }


async def handle_gateway_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    gw = hub._settings.gateway
    if kind == "cmd.gateway.update":
        apply_gateway_update(hub._settings, p)
        await hub._gateway.sync(hub._settings, provider_key=hub._provider_key)
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": not gw.last_error, "running": gw.running, "error": gw.last_error}
    if kind == "cmd.gateway.client.create":
        client = upsert_gateway_client(hub._settings, p)
        if gw.enabled:
            await hub._gateway.sync(hub._settings, provider_key=hub._provider_key)
        else:
            hub._gateway.refresh_lan_urls(hub._settings)
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True, "user": client.user, "token": client.token}
    if kind == "cmd.gateway.client.delete":
        user = str(p.get("user", "")).strip()
        gw.clients = [c for c in gw.clients if c.user != user]
        if gw.enabled:
            await hub._gateway.sync(hub._settings, provider_key=hub._provider_key)
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True}
    if kind == "cmd.gateway.refresh_usage":
        hub._gateway.sync_usage(hub._settings)
        hub._gateway.refresh_lan_urls(hub._settings)
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True}
    raise ValueError(f"unsupported gateway command: {kind}")


def _apply_observer_settings(obs: Any, raw_obs: Any) -> None:
    if not isinstance(raw_obs, dict):
        return
    if "enabled" in raw_obs:
        obs.enabled = bool(raw_obs["enabled"])
    if "model" in raw_obs:
        obs.model = str(raw_obs["model"] or "").strip()
    if "turn_interval" in raw_obs:
        obs.turn_interval = max(1, int(raw_obs["turn_interval"]))
    if "min_interval_seconds" in raw_obs:
        obs.min_interval_seconds = max(2.0, float(raw_obs["min_interval_seconds"]))
    if "max_idle_seconds" in raw_obs:
        obs.max_idle_seconds = max(5.0, float(raw_obs["max_idle_seconds"]))


async def update_settings_command(hub: ControlPlaneHub, p: dict[str, Any]) -> dict[str, Any]:
    mode = p.get("execution_mode")
    if mode in {"provider", "acp"}:
        hub._settings.execution_mode = mode

    prov = hub._settings.provider
    raw_prov = p.get("provider")
    prov_payload: dict[str, Any] = raw_prov if isinstance(raw_prov, dict) else p
    old_kind = prov.kind
    old_url = prov.base_url
    old_model = prov.model
    current_key = hub._configured_provider_key()
    if prov_payload.get("kind") in {"openai", "anthropic", "antigravity", "gateway"}:
        prov.kind = prov_payload["kind"]
    if prov_payload.get("base_url"):
        prov.base_url = str(prov_payload["base_url"]).strip()
    elif prov.kind == "antigravity" and not any(
        h in prov.base_url for h in ("googleapis.com", "127.0.0.1", "localhost")
    ):
        prov.base_url = "https://daily-cloudcode-pa.googleapis.com"
    if prov_payload.get("model"):
        prov.model = str(prov_payload["model"]).strip()
    if prov_payload.get("api_surface") in {"responses", "chat"}:
        prov.api_surface = cast(Literal["responses", "chat"], prov_payload["api_surface"])
    elif "api_surface" not in prov_payload and prov.model != old_model:
        prov.api_surface = infer_api_surface(prov.model)
    if prov_payload.get("reasoning_effort") in {"off", "minimal", "low", "medium", "high", "xhigh", "max"}:
        prov.reasoning_effort = cast(
            Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"],
            prov_payload["reasoning_effort"],
        )
    if "custom_system_prompt" in p:
        hub._settings.custom_system_prompt = str(p["custom_system_prompt"])

    raw_acp = p.get("acp")
    if isinstance(raw_acp, dict):
        apply_acp_payload(hub._settings.acp, raw_acp)
        hub._host_harnesses.clear()

    _apply_observer_settings(hub._settings.observer, p.get("observer"))

    key = (
        (str(prov_payload["api_key"] or "").strip() or None)
        if "api_key" in prov_payload
        else (None if old_kind != prov.kind and prov.kind == "antigravity" else current_key)
    )
    hub._apply_provider_settings(prov, key)
    hub._rebuild_root_harness_if_needed()
    if old_kind != prov.kind or old_url != prov.base_url or current_key != key:
        prov.available_models = []
    if hub._settings.execution_mode == "provider" and (not prov.available_models or p.get("refresh_models") is True):
        await hub._probe_provider(broadcast=False)
    elif hub._settings.execution_mode == "acp" and (
        not hub._settings.acp.model_catalog or not hub._settings.acp.healthy
    ):
        hub._schedule_acp_probe()
    await hub._persist_settings()
    hub.projection.set_settings(hub._settings)
    await hub._broadcast_snapshot()
    return {"ok": True}


async def handle_mcp_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.mcp.upsert":
        srv = MCPServerView.model_validate(p)
        existing = [s for s in hub._settings.mcp_servers if s.name != srv.name]
        existing.append(srv)
        hub._settings.mcp_servers = existing
        hub.mcp_gateway = await rebuild_mcp_gateway(hub.mcp_gateway, hub._settings)
        hub._host_harnesses.clear()
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True, "server": srv.name}
    if kind == "cmd.mcp.delete":
        name = str(p.get("name", "")).strip()
        hub._settings.mcp_servers = [s for s in hub._settings.mcp_servers if s.name != name]
        hub.mcp_gateway = await rebuild_mcp_gateway(hub.mcp_gateway, hub._settings)
        hub._host_harnesses.clear()
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True}
    if kind == "cmd.mcp.test":
        name = str(p.get("name", "")).strip()
        target_srv = next((s for s in hub._settings.mcp_servers if s.name == name), None)
        if target_srv is None:
            raise KeyError(f"unknown MCP server: {name}")
        await hub.mcp_gateway.connect_server(target_srv.name, to_mcp_spec(target_srv))
        sync_mcp_health(hub.mcp_gateway, hub._settings)
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": target_srv.health == "online", "health": target_srv.health, "error": target_srv.error}
    if kind == "cmd.mcp.import_json":
        raw_json = str(p.get("json", ""))
        imported = parse_mcp_json_import(raw_json)
        by_name = {s.name: s for s in hub._settings.mcp_servers}
        for item in imported:
            by_name[item.name] = item
        hub._settings.mcp_servers = list(by_name.values())
        hub.mcp_gateway = await rebuild_mcp_gateway(hub.mcp_gateway, hub._settings)
        hub._host_harnesses.clear()
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True, "imported": [s.name for s in imported]}
    raise ValueError(f"unsupported mcp command: {kind}")


async def handle_skills_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.skills.add_path":
        raw = str(p.get("path", "")).strip()
        if not raw:
            raise ValueError("skill path cannot be empty")
        resolved = str(Path(raw).expanduser().resolve())
        if not Path(resolved).exists():
            raise ValueError(f"skill path does not exist: {resolved}")
        if resolved not in hub._settings.skill_paths:
            hub._settings.skill_paths.append(resolved)
        refresh_skills_view(hub._settings)
        hub._host_harnesses.clear()
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True, "skill_count": len(hub._settings.skills)}
    if kind == "cmd.skills.remove_path":
        raw = str(p.get("path", "")).strip()
        hub._settings.skill_paths = [x for x in hub._settings.skill_paths if x != raw]
        refresh_skills_view(hub._settings)
        hub._host_harnesses.clear()
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True}
    if kind == "cmd.skills.toggle":
        name = str(p.get("name", "")).strip()
        for sk in hub._settings.skills:
            if sk.name == name:
                if "enabled" in p:
                    sk.enabled = bool(p["enabled"])
                if "preload" in p:
                    sk.preload = bool(p["preload"])
                break
        hub._host_harnesses.clear()
        await hub._persist_settings()
        hub.projection.set_settings(hub._settings)
        await hub._broadcast_snapshot()
        return {"ok": True}
    raise ValueError(f"unsupported skills command: {kind}")
