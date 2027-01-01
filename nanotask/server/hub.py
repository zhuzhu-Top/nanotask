"""ControlPlaneHub: WS fan-out, SQLite hydration, multi-turn thread memory, live settings, and SSH probing."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from nanotask.acp import AcpSessionPool
from nanotask.app import (
    AcpRunDriver,
    Harness,
    HostRegistry,
    RunHandle,
    RunSupervisor,
)
from nanotask.core import (
    EventKind,
    Provider,
    RunEvent,
)
from nanotask.packs import (
    BackgroundProcessManager,
    MCPGateway,
    SelfDevManager,
    SubagentRegistry,
)
from nanotask.platform import WorkspaceSnapshotManager, resolve_app_paths
from nanotask.providers import OpenAIProvider
from nanotask.server.capabilities_ops import (
    apply_policy_update,
    rebuild_mcp_gateway,
    refresh_skills_view,
)
from nanotask.server.control_ops import (
    handle_gateway_command,
    handle_mcp_command,
    handle_settings_command,
    handle_skills_command,
    refresh_acp_quota_command,
)
from nanotask.server.debug_bridge import DebugBridge
from nanotask.server.gateway_ops import EmbeddedGatewayController
from nanotask.server.harness_ops import (
    build_acp_mcp_servers,
    build_configured_harness,
    is_custom_injected_harness,
)
from nanotask.server.host_ops import (
    HubHostDirectory,
    build_host_views,
    handle_host_command,
    hydrate_hosts_state,
    persist_hosts_state,
    probe_host_target,
)
from nanotask.server.observer import ObserverService
from nanotask.server.projection import UIProjection
from nanotask.server.protocol import (
    ClientCommand,
    HostView,
    ProviderSettingsView,
    RunDetail,
    RunView,
    ServerMessage,
    SettingsView,
    ThreadView,
)
from nanotask.server.provider_ops import (
    acp_profile_views,
    build_provider_from_view,
    settings_from_harness,
    try_mutate_provider_in_place,
)
from nanotask.server.review_ops import handle_memory_command, handle_observer_command
from nanotask.server.run_ops import (
    can_resume_run,
    fork_run,
    hydrate_threads_and_runs,
    reset_guardrails_streak,
    resume_run,
    start_run,
)
from nanotask.server.thread_ops import handle_thread_command, persist_thread_workspace
from nanotask.storage import MemoryGraphStore, SQLiteStore

WSSender = Callable[[dict[str, Any]], Awaitable[None]]
HostHarnessFactory = Callable[[str, str, bool], Harness]


class ControlPlaneHub:
    """Connects RunSupervisor + EventBus + HostRegistry + SQLite hydration + Settings + DebugBridge."""

    def __init__(
        self,
        *,
        harness: Harness,
        supervisor: RunSupervisor | None = None,
        hosts: HostRegistry | None = None,
        debug_bridge: DebugBridge | None = None,
        harness_factory: HostHarnessFactory | None = None,
        snapshots: WorkspaceSnapshotManager | None = None,
        reload_grace_seconds: float = 0.35,
    ) -> None:
        self.harness = harness
        self.supervisor = supervisor or RunSupervisor()
        self.hosts = hosts or HostRegistry(discover_ssh_config=False)
        self.debug_bridge = debug_bridge or DebugBridge()
        self.snapshots = snapshots or WorkspaceSnapshotManager()
        self.processes = BackgroundProcessManager(resolve_app_paths().logs_dir)
        self.subagents = SubagentRegistry(max_concurrency=3)
        self.mcp_gateway = MCPGateway()
        self.acp_pool = AcpSessionPool()
        self._selfdev_managers: dict[tuple[str, str], SelfDevManager] = {}
        self.reload_requested: bool = False
        self._reload_trigger: Callable[[], None] | None = None
        self._reload_task: asyncio.Task[None] | None = None
        self._acp_probe_task: asyncio.Task[None] | None = None
        self._hub_url: str = ""
        self._hub_token: str = ""
        self._thread_acp_sessions: dict[str, tuple[str, str, str]] = {}
        self._reload_grace_seconds = max(0.0, reload_grace_seconds)
        self._fork_contexts: dict[str, dict[str, Any]] = {}
        self._harness_factory = harness_factory
        self._host_harnesses: dict[tuple[str, str, bool], Harness] = {}
        self._host_probe_state: dict[str, tuple[bool, str, str]] = {"local": (True, "", "")}
        self._hidden_hosts: set[str] = set()
        self._host_directory = HubHostDirectory(self)
        self._uploads: dict[str, tuple[Path, str]] = {}
        self._child_handles: dict[str, RunHandle] = {}
        self._provider: Provider | None = None if harness.is_acp else harness.engine.provider
        self._provider_key: str | None = (
            harness.engine.provider.configured_key
            if not harness.is_acp and isinstance(harness.engine.provider, OpenAIProvider)
            else None
        )
        self._settings = settings_from_harness(harness)
        self._gateway = EmbeddedGatewayController()
        self._gateway.refresh_lan_urls(self._settings)
        self.projection = UIProjection(hosts=self._host_views(), settings=self._settings)
        self._clients: dict[str, WSSender] = {}
        self._broadcast_seq = 0
        self._lock = asyncio.Lock()
        graph_db_path = harness.store.path if isinstance(harness.store, SQLiteStore) else ":memory:"
        self.memory_graph = MemoryGraphStore(graph_db_path)
        self.observer = ObserverService(self, emit_event=self.emit_server_event)
        self.harness.event_bus.add_listener(self._on_run_event)

    async def hydrate_from_store(self, *, max_runs: int = 30) -> None:
        """Restore persisted settings, threads, and recent runs from SQLiteStore on startup."""
        store = self.harness.store
        if not isinstance(store, SQLiteStore):
            return
        await store.mark_active_runs_interrupted()

        saved = await store.get_pack_state("app", "global", "server", "settings")
        if saved is not None:
            _, raw_settings = saved
            try:
                loaded = SettingsView.model_validate(raw_settings)
                loaded.acp.available_profiles = acp_profile_views()
                self._settings = loaded
                refresh_skills_view(self._settings)
                self.projection.set_settings(self._settings)
                self._apply_provider_settings(loaded.provider, self._configured_provider_key())
                self._rebuild_root_harness_if_needed()
                self._update_context_window(loaded.policy.context_window_tokens)
                if self._settings.mcp_servers:
                    self.mcp_gateway = await rebuild_mcp_gateway(self.mcp_gateway, self._settings)
                    self.projection.set_settings(self._settings)
            except Exception:
                pass
        elif os.environ.get("NANOTASK_SUPERVISED") == "1":
            self._settings.policy.self_dev_enabled = True
            self.projection.set_settings(self._settings)
            self._rebuild_root_harness_if_needed()

        await self._hydrate_hosts_state(store)
        await self._gateway.sync(self._settings, provider_key=self._provider_key)
        self.projection.set_settings(self._settings)
        if self._settings.execution_mode == "provider":
            await self._probe_provider(broadcast=False)
        else:
            self._schedule_acp_probe()

        await hydrate_threads_and_runs(self, store, max_runs=max_runs)

    def _host_views(self) -> list[HostView]:
        return build_host_views(self.hosts, self._host_probe_state)

    async def _hydrate_hosts_state(self, store: SQLiteStore) -> None:
        await hydrate_hosts_state(store, self.hosts, self._hidden_hosts)
        self.projection.set_hosts(self._host_views())

    async def _persist_hosts_state(self) -> None:
        await persist_hosts_state(self.harness.store, self.hosts, self._hidden_hosts)

    async def attach_client(self, client_id: str, sender: WSSender) -> None:
        async with self._lock:
            # Existing clients must see pending control state, but joining is not a state change.
            await self._flush_control_state_locked()
            await sender(self._snapshot_message_locked())
            self._clients[client_id] = sender

    async def detach_client(self, client_id: str) -> None:
        async with self._lock:
            self._clients.pop(client_id, None)

    async def handle_command(self, raw: dict[str, Any], *, client_id: str | None = None) -> dict[str, Any]:
        cmd = ClientCommand.model_validate(raw)
        p = cmd.payload
        if cmd.type == "debug.telemetry":
            tel = self.debug_bridge.record_telemetry(p)
            return {"ok": True, "seq": tel.client_seq}
        if cmd.type == "debug.action_ack":
            self.debug_bridge.resolve_action_ack(cmd.request_id, p)
            return {"ok": True}
        if cmd.type.startswith("cmd.run."):
            return await self._handle_run_command(cmd.type, p, client_id=client_id)
        if cmd.type.startswith("cmd.thread."):
            return await self._handle_thread_command(cmd.type, p)
        if cmd.type.startswith("cmd.host."):
            return await self._handle_host_command(cmd.type, p)
        if cmd.type.startswith("cmd.settings."):
            return await self._handle_settings_command(cmd.type, p)
        if cmd.type == "cmd.acp.refresh_quota":
            return await self._refresh_acp_quota()
        if cmd.type.startswith("cmd.mcp."):
            return await self._handle_mcp_command(cmd.type, p)
        if cmd.type.startswith("cmd.skills."):
            return await self._handle_skills_command(cmd.type, p)
        if cmd.type.startswith("cmd.gateway."):
            return await self._handle_gateway_command(cmd.type, p)
        if cmd.type.startswith("cmd.observer."):
            return await handle_observer_command(self, cmd.type, p)
        if cmd.type.startswith("cmd.memory."):
            return await handle_memory_command(self, cmd.type, p)
        return await self._handle_misc_command(cmd.type, p)

    async def _handle_gateway_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_gateway_command(self, kind, p)

    async def _handle_misc_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        if kind == "cmd.policy.update":
            apply_policy_update(self._settings.policy, p)
            if "context_window_tokens" in p:
                self._update_context_window(self._settings.policy.context_window_tokens)
            self._host_harnesses.clear()
            if "self_dev_enabled" in p and self._settings.execution_mode == "acp":
                self._rebuild_root_harness_if_needed(force=True)
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True}
        if kind == "cmd.approval.decide":
            run_id = str(p.get("run_id", ""))
            handle = self.supervisor.get(run_id)
            if handle is None:
                await self._resume_run({"run_id": run_id}, allowed_statuses={"waiting_approval"})
                handle = self._require_handle(run_id)
            if bool(p.get("approve", False)):
                handle.approve_and_resume(str(p.get("call_id", "")) or None)
            else:
                handle.reject_and_resume(str(p.get("reason", "rejected by user")))
            return {"ok": True}
        if kind == "cmd.human.respond":
            run_id = str(p.get("run_id", ""))
            text = str(p.get("text", ""))
            handle = self.supervisor.get(run_id)
            if handle is None:
                await self._resume_run(
                    {"run_id": run_id},
                    allowed_statuses={"need_human"},
                    reset_guardrails=True,
                )
                handle = self._require_handle(run_id)
            reset_guardrails_streak(handle.state)
            handle.provide_human_input_and_resume(text)
            return {"ok": True}
        if kind == "cmd.context.pin":
            return await self._handle_pin(p)
        raise ValueError(f"unsupported command: {kind}")

    async def _handle_run_command(self, kind: str, p: dict[str, Any], *, client_id: str | None) -> dict[str, Any]:
        if kind == "cmd.run.detail":
            if client_id is None:
                raise ValueError("run details require a WebSocket client")
            await self._send_run_detail(client_id, str(p.get("run_id", "")))
            return {"ok": True}
        if kind == "cmd.run.start":
            return await self._start_run(p)
        if kind == "cmd.run.cancel":
            run_id = str(p.get("run_id", ""))
            reason = str(p.get("reason", "user cancelled"))
            if self.supervisor.cancel(run_id, reason=reason):
                self.subagents.cancel_children(run_id, reason)
                return {"ok": True}
            if run_id in self.subagents.children:
                await self.subagents.cancel_one(run_id, reason)
                return {"ok": True}
            return {"ok": False}
        if kind == "cmd.run.steer":
            handle = self._require_handle(str(p.get("run_id", "")))
            await handle.steer_async(str(p.get("text", "")))
            return {"ok": True}
        if kind == "cmd.run.resume":
            return await self._resume_run(p)
        if kind == "cmd.run.fork":
            return await self._fork_run(p)
        raise ValueError(f"unsupported run command: {kind}")

    async def _start_run(self, p: dict[str, Any]) -> dict[str, Any]:
        return await start_run(self, p)

    async def _can_resume(self, view: RunView, status: str) -> bool:
        return await can_resume_run(self, view, status)

    async def _resume_run(
        self,
        p: dict[str, Any],
        *,
        allowed_statuses: set[str] | None = None,
        reset_guardrails: bool = False,
    ) -> dict[str, Any]:
        return await resume_run(
            self, p, allowed_statuses=allowed_statuses, reset_guardrails=reset_guardrails
        )

    async def _fork_run(self, p: dict[str, Any]) -> dict[str, Any]:
        return await fork_run(self, p)

    def _register_fork(self, thread_id: str, title: str, config: dict[str, Any], *, select: bool) -> None:
        fork = self._fork_contexts[thread_id] = config["fork"]
        thread = self.projection.upsert_thread(
            thread_id, host_id=config["host_id"], workspace=config["workspace"], title=title, select=select,
        )
        thread.run_ids = list(fork["run_ids"])
        if select:
            self.projection.select_thread(thread_id)
            self._show_workspace(thread.host_id, thread.workspace)

    async def _handle_thread_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_thread_command(self, kind, p)

    async def _handle_host_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_host_command(self, kind, p)

    def _show_workspace(self, host_id: str, workspace: str) -> None:
        try:
            cfg = self.hosts.get_config(host_id)
        except KeyError:
            return
        if not workspace or (cfg.mode == "local" and not Path(workspace).is_dir()):
            return
        if cfg.workspace != workspace:
            self.hosts.register(cfg.model_copy(update={"workspace": workspace}))
            self.projection.set_hosts(self._host_views())
        if self.projection.snapshot.active_host_id != host_id:
            self.projection.set_active_host(host_id)

    async def _persist_thread_workspace(self, thread: ThreadView) -> None:
        await persist_thread_workspace(self, thread)

    def _invalidate_host_harnesses(self, host_id: str) -> None:
        for key in [k for k in self._host_harnesses if k[0] == host_id]:
            self._host_harnesses.pop(key, None)

    async def _test_host(self, host_id: str) -> dict[str, Any]:
        async def _on_home() -> None:
            self._invalidate_host_harnesses(host_id)
            await self._persist_hosts_state()

        res = await probe_host_target(
            self.hosts,
            self._host_probe_state,
            host_id,
            on_registered_home=_on_home,
        )
        self.projection.set_hosts(self._host_views())
        await self._broadcast_snapshot()
        return res

    async def _handle_settings_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_settings_command(self, kind, p)

    async def _test_acp_settings(self, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_settings_command(self, "cmd.settings.test_acp", p)

    async def _refresh_acp_quota(self) -> dict[str, Any]:
        return await refresh_acp_quota_command(self)

    def _schedule_acp_probe(self) -> None:
        if self._acp_probe_task is not None and not self._acp_probe_task.done():
            return

        async def _probe() -> None:
            try:
                await self._test_acp_settings({})
                await self._persist_settings()
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

        self._acp_probe_task = asyncio.create_task(_probe(), name="nanotask-acp-autoprobe")

    async def _handle_mcp_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_mcp_command(self, kind, p)

    async def _handle_skills_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        return await handle_skills_command(self, kind, p)

    async def _persist_settings(self) -> None:
        if isinstance(self.harness.store, SQLiteStore):
            await self.harness.store.set_pack_state(
                "app", "global", "server", "settings", self._settings.model_dump(mode="json")
            )

    async def _handle_pin(self, p: dict[str, Any]) -> dict[str, Any]:
        run_id = str(p.get("run_id", ""))
        fact = str(p.get("fact", "")).strip()
        if not fact:
            return {"ok": False}
        handle = self.supervisor.get(run_id)
        if handle is not None and fact not in handle.state.pinned_facts:
            handle.state.pinned_facts.append(fact)
        run_view = self.projection.snapshot.runs.get(run_id)
        if run_view is not None and fact not in run_view.context.pinned_facts:
            run_view.context.pinned_facts.append(fact)
            await self.harness.store.set_pack_state(
                "run", run_id, "server", "ui_pins", {"facts": list(run_view.context.pinned_facts)},
            )
            self.projection.snapshot.seq += 1
            await self._broadcast_snapshot()
        return {"ok": True}

    def _configured_provider_key(self) -> str | None:
        return self._provider_key

    def _ensure_provider(self) -> Provider:
        if not self.harness.is_acp:
            self._provider = self.harness.engine.provider
            return self._provider
        if self._provider is None:
            self._provider = build_provider_from_view(self._settings.provider, self._provider_key)
        return self._provider

    def _apply_provider_settings(self, prov: ProviderSettingsView, key: str | None) -> None:
        self._provider_key = key
        if try_mutate_provider_in_place(self._provider, prov, key):
            return
        new_provider = build_provider_from_view(prov, key)
        self._provider = new_provider
        if not self.harness.is_acp:
            self.harness.engine.provider = new_provider
        self._host_harnesses.clear()

    def set_hub_endpoint(self, url: str, token: str = "") -> None:
        clean_url = url.strip().rstrip("/")
        clean_token = token.strip()
        if clean_url == self._hub_url and clean_token == self._hub_token:
            return
        self._hub_url = clean_url
        self._hub_token = clean_token
        self._host_harnesses.clear()
        if self._settings.execution_mode == "acp":
            self._rebuild_root_harness_if_needed(force=True)

    def _rebuild_root_harness_if_needed(self, *, force: bool = False) -> None:
        if is_custom_injected_harness(self):
            return
        want_acp = self._settings.execution_mode == "acp"
        if not force and want_acp == self.harness.is_acp and not want_acp:
            return
        old_target = self.harness.target
        ws = old_target.workspace if old_target else self.hosts.get_config("local").workspace
        self.harness.event_bus.remove_listener(self._on_run_event)
        self.harness = build_configured_harness(
            self, ws, host_id="local", target=old_target, read_only=False
        )
        self.harness.event_bus.add_listener(self._on_run_event)
        self._host_harnesses.clear()

    def _build_acp_mcp_servers(self, workspace: str, *, read_only: bool) -> Any:
        return build_acp_mcp_servers(self, workspace, read_only=read_only)

    def _update_context_window(self, tokens: int) -> None:
        self.harness.set_context_window(tokens)
        for harness in self._host_harnesses.values():
            harness.set_context_window(tokens)
        for handle in (*self.supervisor.resumable_handles(), *self._child_handles.values()):
            if isinstance(handle.executor, AcpRunDriver):
                handle.executor.context_window_tokens = tokens
            elif not isinstance(handle.executor, AcpRunDriver):
                e = handle.engine
                if e.budget.context_window_tokens != tokens:
                    e.budget = replace(e.budget, context_window_tokens=tokens)
                if hasattr(e.context_assembler, "context_window_tokens"):
                    e.context_assembler.context_window_tokens = tokens
        self.projection.update_context_window(tokens)

    async def _probe_provider(self, *, broadcast: bool = True) -> None:
        prov = self._ensure_provider()
        health_fn = getattr(prov, "health", None)
        if not callable(health_fn):
            return
        try:
            cap = await health_fn()
            self._settings.provider.healthy = bool(cap.healthy)
            self._settings.provider.available_models = list(cap.models)
            self._settings.provider.last_error = "" if cap.healthy else "Provider unreachable"
        except Exception as exc:
            self._settings.provider.healthy = False
            self._settings.provider.last_error = str(exc)
        if broadcast:
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()

    def register_upload(self, upload_id: str, path: Path, *, mime_type: str) -> None:
        self._uploads[upload_id] = (path, mime_type)
        while len(self._uploads) > 200:
            oldest_id = next(iter(self._uploads))
            old_entry = self._uploads.pop(oldest_id, None)
            if old_entry is not None:
                with contextlib.suppress(OSError):
                    old_entry[0].unlink(missing_ok=True)

    def resolve_upload_path(self, upload_id: str) -> Path | None:
        entry = self._uploads.get(upload_id)
        return entry[0] if entry is not None else None

    def resolve_artifact_path(self, run_id: str, artifact_id: str) -> Path | None:
        """Return the file path ONLY for an artifact explicitly registered on that run."""
        run_view = self.projection.snapshot.runs.get(run_id)
        if run_view is None:
            return None
        for art in run_view.artifacts:
            if art.id == artifact_id and art.path:
                candidate = Path(art.path)
                if candidate.is_file():
                    return candidate
        return None

    def _harness_for_host(
        self, host_id: str, *, workspace_override: str | None = None, read_only: bool = False,
    ) -> Harness:
        if self._harness_factory is not None:
            workspace = workspace_override or next(
                (h.workspace for h in self.hosts.list_hosts() if h.id == host_id), "",
            )
        else:
            workspace = workspace_override or self.hosts.get_config(host_id).workspace
        cache_key = (host_id, workspace, read_only)
        if cache_key in self._host_harnesses:
            return self._host_harnesses[cache_key]
        if self._harness_factory is not None:
            built = self._harness_factory(host_id, workspace, read_only)
        else:
            base_workspace = self.harness.target.workspace if self.harness.target else "."
            if (
                host_id == "local"
                and not read_only
                and is_custom_injected_harness(self)
                and (workspace_override is None or workspace == base_workspace)
            ):
                return self.harness
            target = self.hosts.create_execution_target(host_id, workspace=workspace)
            built = build_configured_harness(
                self, target.workspace, host_id=host_id, target=target, read_only=read_only
            )
        if built.event_bus is not self.harness.event_bus:
            built.event_bus.add_listener(self._on_run_event)
        built.set_context_window(self._settings.policy.context_window_tokens)
        self._host_harnesses[cache_key] = built
        return built

    async def send_debug_action(self, request_id: str, action: dict[str, Any]) -> bool:
        async with self._lock:
            if not self._clients:
                return False
            first_sender = next(iter(self._clients.values()))
            msg = ServerMessage(
                type="debug.action",
                seq=self.projection.snapshot.seq,
                payload={"request_id": request_id, "action": action},
            ).model_dump(mode="json")
            await first_sender(msg)
            return True

    async def _send_run_detail(self, client_id: str, run_id: str) -> None:
        async with self._lock:
            await self._flush_control_state_locked()
            sender = self._clients.get(client_id)
            if sender is None:
                return
            run = self.projection.snapshot.runs.get(run_id)
            if run is None:
                raise KeyError(f"unknown run_id: {run_id}")
            await sender(ServerMessage(
                type="state.run_detail",
                seq=self.projection.snapshot.seq,
                payload=RunDetail(run=run).model_dump(mode="json"),
            ).model_dump(mode="json"))

    def observer_base_provider(self) -> Provider | None:
        if not self.harness.is_acp:
            return self.harness.engine.provider
        if self._provider is not None:
            return self._provider
        return None

    async def emit_server_event(self, run_id: str, kind: EventKind, payload: dict[str, Any]) -> None:
        event = await self.harness.store.append_event(run_id, kind, payload)
        await self._on_run_event(event)

    async def _on_run_event(self, event: RunEvent) -> None:
        async with self._lock:
            # A command can mutate state and then await persistence before its broadcast.
            # Publish that control state before reducing the next event, not after it.
            await self._flush_control_state_locked()
            run = self.projection.snapshot.runs.get(event.run_id)
            if run is not None:
                if event.kind == EventKind.CONTEXT_BUILT and event.payload.get("acp_session_id"):
                    self._thread_acp_sessions[run.thread_id] = (
                        str(event.payload["acp_session_id"]),
                        str(event.payload.get("acp_profile") or self._settings.acp.profile),
                        run.workspace,
                    )
                elif event.kind == EventKind.ERROR_RAISED and event.payload.get("kind") == "session_lost":
                    self._thread_acp_sessions.pop(run.thread_id, None)
            can_resume = (event.kind == EventKind.RUN_FINISHED and run is not None
                          and await self._can_resume(run, str(event.payload.get("status"))))
            patch = self.projection.apply_event(event, can_resume=can_resume)
            msg = ServerMessage(type="state.patch", seq=patch["seq"], payload=patch).model_dump(mode="json")
            await self._broadcast_locked(msg)
        self.observer.notify_event(event)

    async def broadcast_snapshot(self) -> None:
        await self._broadcast_snapshot()

    async def _broadcast_snapshot(self) -> None:
        async with self._lock:
            await self._broadcast_locked(self._snapshot_message_locked())

    def _snapshot_message_locked(self) -> dict[str, Any]:
        snap = self.projection.workspace_snapshot()
        return ServerMessage(
            type="state.snapshot",
            seq=snap.seq,
            payload=snap.model_dump(mode="json"),
        ).model_dump(mode="json")

    async def _flush_control_state_locked(self) -> None:
        # Control commands do not hold the hub lock across I/O. If one updates
        # the projection during fan-out, publish the newer state too.
        while self._broadcast_seq != self.projection.snapshot.seq:
            if not self._clients:
                self._broadcast_seq = self.projection.snapshot.seq
                break
            await self._broadcast_locked(self._snapshot_message_locked())

    async def _broadcast_locked(self, msg: dict[str, Any]) -> None:
        for cid, sender in list(self._clients.items()):
            try:
                await sender(msg)
            except Exception:
                self._clients.pop(cid, None)
        self._broadcast_seq = msg["seq"]

    def _require_handle(self, run_id: str) -> Any:
        handle = self.supervisor.get(run_id)
        if handle is None:
            raise KeyError(f"unknown run_id: {run_id}")
        return handle

    def _on_child_handle(self, handle: RunHandle) -> None:
        self._child_handles[handle.run_id] = handle
        tokens = self._settings.policy.context_window_tokens
        e = handle.engine
        if e.budget.context_window_tokens != tokens:
            e.budget = replace(e.budget, context_window_tokens=tokens)
        if hasattr(e.context_assembler, "context_window_tokens"):
            e.context_assembler.context_window_tokens = tokens
        child_task = self.subagents.children[handle.run_id].task

        def on_done(_: object) -> None:
            self._child_handles.pop(handle.run_id, None)
            self._schedule_reload_if_idle()

        assert child_task is not None
        child_task.add_done_callback(on_done)

    def set_reload_trigger(self, trigger: Callable[[], None]) -> None:
        self._reload_trigger = trigger

    async def request_supervised_reload(self, reason: str = "") -> dict[str, Any]:
        """Request graceful supervised exit (code 75) so the external watchdog hot-reloads NanoTask."""
        if self._reload_trigger is None:
            return {
                "ok": False,
                "supervised": False,
                "message": "Server is not running under `nanotask ui --supervised`. Restart manually or launch with `--supervised`.",
            }
        self.reload_requested = True
        self._schedule_reload_if_idle()
        return {
            "ok": True,
            "supervised": True,
            "reloading": True,
            "reason": reason,
        }

    def _has_live_runs(self) -> bool:
        return bool(self.supervisor.active_run_ids()) or any(
            child.task is not None and not child.task.done() for child in self.subagents.children.values()
        )

    def _schedule_reload_if_idle(self) -> None:
        if not self.reload_requested or self._reload_task is not None or self._has_live_runs():
            return

        async def _delayed_shutdown() -> None:
            try:
                await asyncio.sleep(self._reload_grace_seconds)
                if not self._has_live_runs() and self._reload_trigger is not None:
                    self._reload_trigger()
            finally:
                self._reload_task = None

        self._reload_task = asyncio.create_task(_delayed_shutdown())

    async def close(self) -> None:
        if self._reload_task is not None:
            self._reload_task.cancel()
        if self._acp_probe_task is not None and not self._acp_probe_task.done():
            self._acp_probe_task.cancel()
        self.harness.event_bus.remove_listener(self._on_run_event)
        await self.observer.close()
        self.memory_graph.close()
        await self.supervisor.close()
        await self.subagents.close_all()
        await self.processes.close()
        await self._gateway.close()
        await self.mcp_gateway.close()
        await self.acp_pool.close_all()
        await self.hosts.close()

