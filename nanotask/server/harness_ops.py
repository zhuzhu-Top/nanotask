"""Harness & ACP MCP bridge assembly helpers for ControlPlaneHub."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from nanotask.acp import McpEnvVar, McpServerStdio
from nanotask.app import Harness, acp_harness, coding_harness
from nanotask.core import ExecutionTarget, RunBudget
from nanotask.packs import SelfDevManager
from nanotask.server.capabilities_ops import enabled_skill_paths, load_preloaded_skill_bodies
from nanotask.server.mcp_bridge import expected_bridge_tool_names
from nanotask.storage import SQLiteStore

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub


def advertised_acp_tools(hub: ControlPlaneHub, workspace: str, *, read_only: bool) -> tuple[str, ...]:
    acp = hub._settings.acp
    pol = hub._settings.policy
    if not acp.expose_nanotask_mcp or acp.mcp_tool_scope == "none":
        return ()
    resolved = Path(workspace).resolve()
    is_git = (resolved / ".git").exists() or any((p / ".git").exists() for p in resolved.parents)
    return expected_bridge_tool_names(
        scope=acp.mcp_tool_scope,
        read_only=read_only,
        has_remote_hosts=len(hub.hosts.list_hosts()) > 1,
        is_git_repo=is_git,
        self_dev_enabled=pol.self_dev_enabled,
        has_hub_url=bool(hub._hub_url),
        deny_tools=pol.deny_tools,
    )


def build_acp_mcp_servers(
    hub: ControlPlaneHub, workspace: str, *, read_only: bool
) -> tuple[McpServerStdio, ...]:
    servers: list[McpServerStdio] = []
    acp = hub._settings.acp
    pol = hub._settings.policy
    if acp.expose_nanotask_mcp and acp.mcp_tool_scope != "none":
        prefix = [] if getattr(sys, "frozen", False) else ["-m", "nanotask"]
        args = [
            *prefix,
            "mcp-bridge",
            "--workspace",
            workspace,
            "--scope",
            acp.mcp_tool_scope,
        ]
        if read_only:
            args.append("--read-only")
        if isinstance(hub.harness.store, SQLiteStore) and hub.harness.store.path != ":memory:":
            args.extend(["--db", hub.harness.store.path])
        if hub._hub_url:
            args.extend(["--hub-url", hub._hub_url])
        for tool_name in pol.deny_tools:
            args.extend(["--deny-tool", tool_name])
        if not pol.redact_secrets:
            args.append("--no-redact-secrets")
        if not pol.self_dev_enabled:
            args.append("--no-self-dev")
        env_vars = [McpEnvVar(name="NANOTASK_HUB_TOKEN", value=hub._hub_token)] if hub._hub_token else []
        servers.append(McpServerStdio(name="nanotask", command=sys.executable, args=args, env=env_vars))

    for srv in hub._settings.mcp_servers:
        if srv.enabled and srv.transport == "stdio" and srv.command:
            servers.append(
                McpServerStdio(
                    name=srv.name,
                    command=srv.command,
                    args=list(srv.args),
                    env=[McpEnvVar(name=k, value=v) for k, v in srv.env.items()],
                )
            )
    return tuple(servers)


def is_custom_injected_harness(hub: ControlPlaneHub) -> bool:
    """Preserve custom test/SDK harnesses that aren't backed by default coding_harness."""
    return (
        hub.harness.profile_name != "default"
        or (
            hub.harness.target is None
            and not hub._settings.mcp_servers
            and not hub._settings.skill_paths
            and not hub._settings.custom_system_prompt
        )
    )


def build_configured_harness(
    hub: ControlPlaneHub,
    workspace: str,
    *,
    host_id: str,
    target: ExecutionTarget | None,
    read_only: bool,
) -> Harness:
    pol = hub._settings.policy
    budget = RunBudget(
        max_turns=pol.max_turns,
        max_seconds=pol.max_seconds,
        context_window_tokens=pol.context_window_tokens,
    )
    ask_tools = list(pol.ask_tools)
    if pol.self_dev_enabled and pol.self_dev_require_approval and "selfdev_reload" not in ask_tools:
        ask_tools.append("selfdev_reload")
    has_remote_hosts = len(hub.hosts.list_hosts()) > 1
    if hub._settings.execution_mode == "acp":
        acp = hub._settings.acp
        return acp_harness(
            workspace,
            profile_id=acp.profile,
            command=acp.command,
            extra_args=tuple(acp.args),
            model=acp.model,
            effort=acp.effort,
            auto_compact_override=acp.auto_compact_override,
            mcp_servers=build_acp_mcp_servers(hub, workspace, read_only=read_only),
            advertised_tools=advertised_acp_tools(hub, workspace, read_only=read_only),
            permission_mode=acp.permission_mode,
            ask_tools=ask_tools,
            deny_tools=pol.deny_tools,
            self_dev_enabled=pol.self_dev_enabled,
            context_window_tokens=pol.context_window_tokens,
            custom_system_prompt=hub._settings.custom_system_prompt,
            skill_paths=enabled_skill_paths(hub._settings),
            preloaded_skill_bodies=load_preloaded_skill_bodies(hub._settings),
            host_directory=hub._host_directory if has_remote_hosts else None,
            read_only=read_only,
            pool=hub.acp_pool,
            store=hub.harness.store,
            target=target,
        )
    return coding_harness(
        workspace,
        provider=hub._ensure_provider(),
        target=target,
        store=hub.harness.store,
        budget=budget,
        read_only=read_only,
        mcp_gateway=hub.mcp_gateway if hub._settings.mcp_servers else None,
        skill_paths=enabled_skill_paths(hub._settings),
        preloaded_skill_bodies=load_preloaded_skill_bodies(hub._settings),
        custom_system_prompt=hub._settings.custom_system_prompt,
        exec_policy=pol.default_exec_policy,
        ask_tools=ask_tools,
        deny_tools=pol.deny_tools,
        redact_secrets=pol.redact_secrets,
        media_retention_turns=pol.media_retention_turns,
        process_manager=hub.processes,
        host_directory=hub._host_directory if has_remote_hosts else None,
        exec_recorder=hub._host_directory if has_remote_hosts else None,
        subagent_registry=hub.subagents,
        child_event_listener=hub._on_run_event,
        on_child_handle=hub._on_child_handle,
        selfdev_manager=selfdev_manager_for(hub, host_id, workspace),
        self_dev_enabled=pol.self_dev_enabled,
        on_selfdev_reload=hub.request_supervised_reload if pol.self_dev_enabled else None,
    )


def selfdev_manager_for(hub: ControlPlaneHub, host_id: str, workspace: str) -> SelfDevManager | None:
    if host_id != "local":
        return None
    resolved = str(Path(workspace).resolve())
    key = (host_id, resolved)
    if key in hub._selfdev_managers:
        return hub._selfdev_managers[key]
    for candidate in (Path(resolved), *Path(resolved).parents):
        if (candidate / ".git").exists():
            mgr = SelfDevManager(str(candidate))
            hub._selfdev_managers[key] = mgr
            return mgr
    return None
