"""Stdio MCP bridge exposing NanoTask Host/SSH/SelfDev/Pack tools to external ACP agents."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import httpx

from nanotask.app import HostConfig, HostRegistry, McpToolScope
from nanotask.core import (
    CancellationToken,
    ExecutionTarget,
    Hook,
    HookAction,
    HookPipeline,
    RunState,
    Store,
    Tool,
    ToolCall,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    new_id,
    tool,
)
from nanotask.packs import (
    FsPack,
    GitIsoPack,
    PolicyPack,
    RemoteHostsPack,
    SelfDevManager,
    SelfDevPack,
    ShellPack,
)
from nanotask.packs.web import WebPack
from nanotask.platform import LocalTarget, SSHTarget, resolve_app_paths
from nanotask.storage import InMemoryStore, SQLiteStore

_REMOTE_HOST_TOOL_NAMES = frozenset({"host_list", "host_connect", "host_transfer"})
_SELFDEV_TOOL_NAMES = frozenset({
    "worktree",
    "read_lints",
    "inspect_run_trace",
    "selfdev_reload",
    "ui_state_inspect",
})
_TARGET_EXEC_TOOL_NAMES = frozenset({
    "read",
    "write",
    "edit",
    "apply_patch",
    "delete",
    "move",
    "list_dir",
    "glob",
    "grep",
    "exec",
    "process",
})


class _BridgeHostDirectory:
    """Minimal HostDirectory adapter backed by HostRegistry for standalone MCP bridge processes."""

    def __init__(self, hosts: HostRegistry) -> None:
        self._hosts = hosts

    def list_hosts_info(self) -> list[dict[str, Any]]:
        return [
            {
                "id": h.id,
                "mode": h.mode,
                "host": h.host,
                "workspace": h.workspace,
                "connected": h.connected,
            }
            for h in self._hosts.list_hosts()
        ]

    def resolve_host_id(self, ref: str) -> str:
        return self._hosts.resolve_host_id(ref)

    def get_target(self, host_id: str) -> ExecutionTarget:
        return self._hosts.create_execution_target(host_id, unrestricted_remote=True)

    async def probe_host(self, host_id: str) -> dict[str, Any]:
        cfg = self._hosts.get_config(host_id)
        if cfg.mode == "local":
            return {"ok": True, "host_id": host_id, "workspace": cfg.workspace}
        target = self._hosts.create_execution_target(host_id)
        if not isinstance(target, SSHTarget):
            return {"ok": True, "host_id": host_id, "workspace": cfg.workspace}
        ok, home_dir, os_info, err = await target.probe(timeout=10.0)
        return {
            "ok": ok,
            "host_id": host_id,
            "workspace": home_dir if ok and cfg.workspace == "/" else cfg.workspace,
            "os_info": os_info,
            "error": err,
        }


class _BridgeRegistrar:
    def __init__(self, tools: ToolRegistry, hooks: HookPipeline, closers: list[Callable[[], Any]]) -> None:
        self._tools = tools
        self._hooks = hooks
        self._closers = closers

    def add_tool(self, tool_impl: Tool) -> None:
        self._tools.register(tool_impl)

    def add_hook(self, hook: Hook) -> None:
        self._hooks.add(hook)

    def add_verifier(self, verifier: Any) -> None:
        return None

    def set_context_assembler(self, assembler: Any) -> None:
        return None

    def on_close(self, callback: Callable[[], Awaitable[None] | None]) -> None:
        self._closers.append(callback)


class BridgeToolkit:
    """In-process callable toolkit exposing filtered NanoTask tools with PolicyPack hooks."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        hooks: HookPipeline,
        target: ExecutionTarget,
        store: Store,
        closers: Sequence[Callable[[], Any]],
        prefix: str = "nt_",
    ) -> None:
        self._registry = registry
        self._hooks = hooks
        self._target = target
        self._store = store
        self._closers = list(closers)
        self._prefix = prefix
        self._state = RunState(run_id=new_id("mcp"), thread_id=new_id("mcp_thread"))
        self._public_to_internal: dict[str, str] = {}
        self._specs: list[ToolSpec] = []
        for spec in self._registry.specs():
            pub_name = (
                spec.name
                if spec.name in _REMOTE_HOST_TOOL_NAMES or spec.name in _SELFDEV_TOOL_NAMES
                else f"{prefix}{spec.name}"
            )
            self._public_to_internal[pub_name] = spec.name
            self._specs.append(
                ToolSpec(
                    name=pub_name,
                    description=spec.description,
                    parameters=spec.parameters,
                    read_only=spec.read_only,
                    idempotent=spec.idempotent,
                    tags=spec.tags,
                )
            )

    def list_specs(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs)

    async def call_tool(self, public_name: str, arguments: dict[str, Any] | None = None) -> tuple[str, bool]:
        internal_name = self._public_to_internal.get(public_name)
        if internal_name is None:
            raise KeyError(f"unknown bridge tool: {public_name}")
        tool_impl = self._registry.get(internal_name)
        if tool_impl is None:
            raise KeyError(f"unregistered bridge tool: {internal_name}")

        call = ToolCall(id=new_id("call"), name=internal_name, arguments=dict(arguments or {}))
        decision, updated = await self._hooks.run_before_tool(self._state, call)
        if decision.action in {HookAction.DENY, HookAction.PAUSE_FOR_APPROVAL, HookAction.NEED_HUMAN}:
            return f"Denied by policy: {decision.reason}", True

        ctx = ToolContext(
            run_id=self._state.run_id,
            turn=0,
            call_id=updated.id,
            cancel=CancellationToken(),
            state=self._state,
        )
        raw_res: ToolResult = await tool_impl.execute(updated.arguments, ctx)
        final_res = await self._hooks.run_after_tool(self._state, updated, raw_res)
        return final_res.plain_text(), final_res.is_error

    async def close(self) -> None:
        for cb in self._closers:
            with contextlib.suppress(Exception):
                out = cb()
                if out is not None and hasattr(out, "__await__"):
                    await out
        await self._target.close()
        if isinstance(self._store, SQLiteStore):
            self._store.close()


def expected_bridge_tool_names(
    *,
    scope: McpToolScope,
    read_only: bool,
    has_remote_hosts: bool,
    is_git_repo: bool,
    self_dev_enabled: bool,
    has_hub_url: bool,
    deny_tools: Sequence[str] = (),
) -> tuple[str, ...]:
    """Predict the exposed MCP tool names (with `nanotask:` namespace) for UI projection."""
    if scope == "none":
        return ()
    denied = set(deny_tools)
    names: list[str] = ["host_list", "host_connect"]
    if not read_only:
        names.append("host_transfer")
    names.append("read_lints")
    if self_dev_enabled:
        names.append("inspect_run_trace")
        if has_hub_url:
            names.append("ui_state_inspect")
    if not read_only and is_git_repo:
        names.append("worktree")
    if not read_only and self_dev_enabled and has_hub_url:
        names.append("selfdev_reload")

    if scope == "all" or has_remote_hosts:
        for tname in ("read", "list_dir", "glob", "grep"):
            if tname not in denied:
                names.append(f"nt_{tname}")
        if not read_only:
            for tname in ("write", "edit", "apply_patch", "delete", "move", "exec", "process"):
                if tname not in denied:
                    names.append(f"nt_{tname}")
    return tuple(f"nanotask:{n}" for n in names if n not in denied)


def _make_hub_reload_callback(hub_url: str, hub_token: str) -> Callable[[str], Awaitable[dict[str, Any]]]:
    base = hub_url.rstrip("/")
    headers = {"Authorization": f"Bearer {hub_token}"} if hub_token else {}

    async def _reload(reason: str) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{base}/api/selfdev/reload",
                json={"reason": reason},
                headers=headers,
            )
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {"raw": resp.text}
            if resp.status_code == 409 and isinstance(data, dict) and data.get("supervised") is False:
                return {
                    **data,
                    "message": (
                        "当前未处于 `--supervised` 受控模式，无法自动热重启。"
                        "请使用 `python -m nanotask ui --supervised ...` 启动服务后再调用 selfdev_reload。"
                    ),
                }
            resp.raise_for_status()
            return dict(data) if isinstance(data, dict) else {"ok": True, "result": data}

    return _reload


def _register_ui_state_tool(registrar: _BridgeRegistrar, hub_url: str, hub_token: str) -> None:
    base = hub_url.rstrip("/")
    headers = {"Authorization": f"Bearer {hub_token}"} if hub_token else {}

    @tool(
        name="ui_state_inspect",
        description="Inspect live NanoTask WebUI projection, frontend window/console errors, and state diff via the running ControlPlaneHub.",
        read_only=True,
    )
    async def ui_state_inspect(diff: bool = False) -> str:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{base}/api/debug/ui-state",
                params={"diff": "1" if diff else "0"},
                headers=headers,
            )
            resp.raise_for_status()
            return resp.text

    registrar.add_tool(ui_state_inspect)


async def _hydrate_bridge_hosts(store: Store, hosts_json: str) -> HostRegistry:
    hosts = HostRegistry(discover_ssh_config=True)
    if isinstance(store, SQLiteStore):
        saved = await store.get_pack_state("app", "global", "server", "hosts")
        if saved is not None:
            _, raw = saved
            for hid in raw.get("hidden_hosts", []) or ():
                if isinstance(hid, str) and hid != "local":
                    await hosts.remove(hid)
            for item in raw.get("hosts", []) or ():
                if isinstance(item, dict):
                    with contextlib.suppress(Exception):
                        hosts.register(HostConfig.model_validate(item))
    if hosts_json.strip():
        loaded = json.loads(hosts_json)
        if isinstance(loaded, list):
            for item in loaded:
                if isinstance(item, dict):
                    hosts.register(HostConfig.model_validate(item))
    return hosts


def _filter_bridge_registry(
    raw_registry: ToolRegistry,
    *,
    scope: McpToolScope,
    read_only: bool,
    has_remote_hosts: bool,
) -> ToolRegistry:
    filtered = ToolRegistry()
    allowed_set = (
        _REMOTE_HOST_TOOL_NAMES | _SELFDEV_TOOL_NAMES | (_TARGET_EXEC_TOOL_NAMES if has_remote_hosts else set())
        if scope == "remote_and_selfdev"
        else None
    )
    for name in raw_registry.names():
        t = raw_registry.get(name)
        if t is None:
            continue
        if read_only and not t.spec.read_only:
            continue
        if allowed_set is not None and name not in allowed_set:
            continue
        filtered.register(t)
    return filtered


async def build_bridge_toolkit(
    *,
    workspace: str | Path,
    scope: McpToolScope = "remote_and_selfdev",
    read_only: bool = False,
    db_path: Path | None = None,
    hosts_json: str = "",
    deny_tools: Sequence[str] = (),
    redact_secrets: bool = True,
    self_dev_enabled: bool = True,
    hub_url: str = "",
    hub_token: str = "",
) -> BridgeToolkit:
    """Build a filtered BridgeToolkit from workspace, optional SQLite hosts state, and hub endpoint."""
    paths = resolve_app_paths()
    store: Store = SQLiteStore(db_path) if db_path is not None and db_path.exists() else InMemoryStore()
    hosts = await _hydrate_bridge_hosts(store, hosts_json)

    ws_resolved = str(Path(workspace).expanduser().resolve())
    exec_target = LocalTarget(ws_resolved, extra_read_roots=(paths.artifacts_dir,))
    directory = _BridgeHostDirectory(hosts)

    def _resolve_target(ref: str) -> ExecutionTarget:
        return directory.get_target(directory.resolve_host_id(ref))

    raw_registry = ToolRegistry()
    hooks = HookPipeline()
    closers: list[Callable[[], Any]] = []
    registrar = _BridgeRegistrar(raw_registry, hooks, closers)

    PolicyPack(
        deny_tools=deny_tools,
        default_action="allow",
        redact_secrets=redact_secrets,
    ).register(registrar)
    RemoteHostsPack(directory, read_only=read_only).register(registrar)

    git_root = next(
        (p for p in (Path(ws_resolved), *Path(ws_resolved).parents) if (p / ".git").exists()),
        None,
    )
    selfdev_mgr = SelfDevManager(str(git_root)) if git_root is not None else None
    clean_hub_url = hub_url.strip()
    reload_cb = _make_hub_reload_callback(clean_hub_url, hub_token.strip()) if clean_hub_url and self_dev_enabled else None
    SelfDevPack(
        exec_target,
        read_only=read_only,
        store=store,
        manager=selfdev_mgr,
        self_dev_enabled=self_dev_enabled,
        on_reload=reload_cb,
    ).register(registrar)
    if clean_hub_url and self_dev_enabled:
        _register_ui_state_tool(registrar, clean_hub_url, hub_token.strip())

    has_remote_hosts = len(hosts.list_hosts()) > 1
    if scope == "all" or has_remote_hosts:
        FsPack(exec_target, read_only=read_only, target_resolver=_resolve_target).register(registrar)
        if not read_only:
            ShellPack(exec_target, target_resolver=_resolve_target).register(registrar)
    if scope == "all":
        WebPack().register(registrar)
        if git_root is not None:
            GitIsoPack(exec_target).register(registrar)

    filtered = _filter_bridge_registry(
        raw_registry,
        scope=scope,
        read_only=read_only,
        has_remote_hosts=has_remote_hosts,
    )
    return BridgeToolkit(
        registry=filtered,
        hooks=hooks,
        target=exec_target,
        store=store,
        closers=closers,
    )


async def serve_mcp_stdio(toolkit: BridgeToolkit) -> None:
    """Serve `toolkit` over standard input/output using the official `mcp` Python SDK."""
    try:
        import mcp.types as mcp_types
        from mcp.server.lowlevel import Server
        from mcp.server.stdio import stdio_server
    except ImportError as exc:
        raise RuntimeError("nanotask mcp-bridge requires `mcp`; install `nanotask[mcp]`") from exc

    server = Server("nanotask-mcp-bridge")

    async def _list_tools() -> list[mcp_types.Tool]:
        return [
            mcp_types.Tool(
                name=spec.name,
                description=spec.description,
                inputSchema=spec.parameters,
            )
            for spec in toolkit.list_specs()
        ]

    async def _call_tool(name: str, arguments: dict[str, Any] | None) -> list[mcp_types.TextContent]:
        text, is_error = await toolkit.call_tool(name, arguments or {})
        if is_error:
            raise RuntimeError(text)
        return [mcp_types.TextContent(type="text", text=text)]

    server.list_tools()(_list_tools)  # type: ignore[no-untyped-call]
    server.call_tool()(_call_tool)

    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        await toolkit.close()
