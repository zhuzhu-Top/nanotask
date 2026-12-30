"""ControlPlaneHub: WS fan-out, SQLite hydration, multi-turn thread memory, live settings, and SSH probing."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal, cast

from nanotask.acp import (
    AcpSessionPool,
    McpEnvVar,
    McpServerStdio,
    get_acp_profile,
)
from nanotask.app import (
    AcpRunDriver,
    Harness,
    HostConfig,
    HostRegistry,
    RunHandle,
    RunSupervisor,
    acp_harness,
    coding_harness,
)
from nanotask.app.recovery import load_recovery_state
from nanotask.core import (
    EventKind,
    ExecutionTarget,
    Provider,
    RunBudget,
    RunEvent,
    new_id,
)
from nanotask.packs import (
    BackgroundProcessManager,
    MCPGateway,
    SelfDevManager,
    SubagentRegistry,
)
from nanotask.platform import SSHTarget, WorkspaceSnapshotManager, resolve_app_paths
from nanotask.providers import OpenAIProvider, infer_api_surface
from nanotask.server.attachments_ops import resolve_attachments
from nanotask.server.capabilities_ops import (
    apply_policy_update,
    enabled_skill_paths,
    load_preloaded_skill_bodies,
    parse_mcp_json_import,
    rebuild_mcp_gateway,
    refresh_skills_view,
    sync_mcp_health,
    to_mcp_spec,
)
from nanotask.server.debug_bridge import DebugBridge
from nanotask.server.gateway_ops import (
    EmbeddedGatewayController,
    apply_gateway_update,
    upsert_gateway_client,
)
from nanotask.server.mcp_bridge import expected_bridge_tool_names
from nanotask.server.projection import UIProjection
from nanotask.server.protocol import (
    ClientCommand,
    HostView,
    MCPServerView,
    MissionView,
    ProviderSettingsView,
    RunDetail,
    RunView,
    ServerMessage,
    SettingsView,
    ThreadView,
)
from nanotask.server.provider_ops import (
    acp_profile_views,
    apply_acp_payload,
    build_provider_from_view,
    probe_acp_into,
    refresh_acp_quota_into,
    settings_from_harness,
    test_provider_into,
    try_mutate_provider_in_place,
)
from nanotask.server.thread_ops import collect_thread_context, extract_run_history
from nanotask.storage import SQLiteStore

WSSender = Callable[[dict[str, Any]], Awaitable[None]]
HostHarnessFactory = Callable[[str, str, bool], Harness]
_RESUME_STATUSES = {"interrupted", "failed", "cancelled"}


class _HubHostDirectory:
    """Bridges ControlPlaneHub's multi-host registry, live probing, and terminal task logger into RemoteHostsPack."""

    def __init__(self, hub: ControlPlaneHub) -> None:
        self._hub = hub

    def list_hosts_info(self) -> list[dict[str, Any]]:
        return [h.model_dump(mode="json") for h in self._hub._host_views()]

    def resolve_host_id(self, ref: str) -> str:
        return self._hub.hosts.resolve_host_id(ref)

    def get_target(self, host_id: str) -> ExecutionTarget:
        return self._hub.hosts.create_execution_target(host_id, unrestricted_remote=True)

    async def probe_host(self, host_id: str) -> dict[str, Any]:
        return await self._hub._test_host(host_id)

    def record_exec_start(self, host_id: str, command: str, cwd: str) -> str | None:
        return self._hub.processes.record_foreground_start(f"[{host_id}] {command}", cwd=cwd)

    def record_exec_finish(
        self,
        task_id: str | None,
        *,
        exit_code: int,
        stdout: str,
        stderr: str,
        timed_out: bool,
    ) -> None:
        if task_id is not None:
            self._hub.processes.record_foreground_finish(
                task_id,
                exit_code=exit_code,
                stdout=stdout,
                stderr=stderr,
                timed_out=timed_out,
            )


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
        self._host_directory = _HubHostDirectory(self)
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

        workspaces = {row["id"]: row for row in await store.list_workspaces()}
        for thread_row in await store.list_threads():
            config = thread_row["config"]
            workspace = workspaces[thread_row["workspace_id"]]
            self.projection.upsert_thread(
                thread_row["id"], host_id=workspace["host_id"], workspace=workspace["root_path"],
                title=thread_row["title"], select=False,
            )
            if "fork" in config:
                self._register_fork(str(thread_row["id"]), str(thread_row["title"]), config, select=False)
        runs = await store.list_runs()
        for row in reversed(runs[:max_runs]):
            rid = str(row["id"])
            tid = str(row["thread_id"])
            snap_meta = await store.get_pack_state("run", rid, "server", "snapshot")
            snap_id = str(snap_meta[1].get("snapshot_id", "")) if snap_meta else ""
            snap_backend = str(snap_meta[1].get("backend", "")) if snap_meta else ""
            checkpoint = await store.load_latest_checkpoint(rid)
            cp_data = checkpoint.state_snapshot if checkpoint else {}
            pack_data = cp_data.get("pack_data", {})
            meta_record = await store.get_pack_state("run", rid, "server", "metadata")
            meta = meta_record[1] if meta_record else {**pack_data.get("server_run", {}), **cp_data.get("metadata", {})}
            run_mode = cast(
                Literal["provider", "acp"],
                meta.get("execution_mode") if meta.get("execution_mode") in {"provider", "acp"} else self._settings.execution_mode,
            )
            view = self.projection.register_run(
                rid,
                tid,
                parent_run_id=row.get("parent_run_id"),
                host_id=str(meta.get("host_id", "local")),
                workspace=str(meta.get("workspace", self.harness.target.workspace if self.harness.target else ".")),
                role=str(meta.get("role", "")),
                background=bool(meta.get("background", False)),
                execution_mode=run_mode,
                model=str(meta.get("model") or self._settings.active_model(run_mode)),
                system_prompt=self.harness.system_prompt,
                tools=list(self.harness.tool_names()) if (run_mode == "acp") == self.harness.is_acp else [],
                checkpoint_snapshot_id=snap_id,
                checkpoint_backend=snap_backend,
            )
            events = await store.list_events(rid)
            self.projection.apply_events(events)
            acp_meta = pack_data.get("acp")
            if isinstance(acp_meta, dict) and acp_meta.get("session_id"):
                self._thread_acp_sessions[tid] = (
                    str(acp_meta["session_id"]),
                    str(acp_meta.get("profile") or self._settings.acp.profile),
                    view.workspace,
                )
            if view.mission is None and (mission := pack_data.get("mission")):
                view.mission = MissionView.model_validate(mission)
            pins = await store.get_pack_state("run", rid, "server", "ui_pins")
            view.context.pinned_facts = list(dict.fromkeys([
                *cp_data.get("pinned_facts", []), *view.context.pinned_facts,
                *(pins[1].get("facts", []) if pins else []),
            ]))
            view.status = str(row["status"])
            view.can_resume = await self._can_resume(view, view.status)
            view.outcome = row.get("outcome")
            view.error = row.get("error") or view.error
            if view.status in {"completed", "failed", "cancelled", "interrupted"}:
                view.final_text = str(row.get("final_text") or "")

        active = self.projection.snapshot.threads.get(self.projection.snapshot.active_thread_id)
        if active is not None:
            self._show_workspace(active.host_id, active.workspace)

    def _host_views(self) -> list[HostView]:
        statuses: list[HostView] = []
        for h in self.hosts.list_hosts():
            cfg = self.hosts.get_config(h.id)
            probed = self._host_probe_state.get(h.id)
            connected = probed[0] if probed is not None else h.connected
            os_info = probed[1] if probed is not None else ""
            err = probed[2] if probed is not None else ""
            statuses.append(
                HostView(
                    id=h.id,
                    mode=h.mode,
                    host=h.host,
                    workspace=h.workspace,
                    port=cfg.port,
                    identity_file=cfg.identity_file,
                    has_password=bool(cfg.password),
                    connected=connected,
                    os_info=os_info,
                    last_error=err,
                )
            )
        return statuses

    async def _hydrate_hosts_state(self, store: SQLiteStore) -> None:
        saved = await store.get_pack_state("app", "global", "server", "hosts")
        if saved is None:
            return
        _, raw = saved
        hidden = raw.get("hidden_hosts", [])
        if isinstance(hidden, list):
            for hid in hidden:
                if isinstance(hid, str) and hid != "local":
                    self._hidden_hosts.add(hid)
                    await self.hosts.remove(hid)
        custom = raw.get("hosts", [])
        if isinstance(custom, list):
            for item in custom:
                if not isinstance(item, dict):
                    continue
                try:
                    cfg = HostConfig.model_validate(item)
                    if cfg.id not in self._hidden_hosts:
                        self.hosts.register(cfg)
                except Exception:
                    continue
        self.projection.set_hosts(self._host_views())

    async def _persist_hosts_state(self) -> None:
        store = self.harness.store
        if not isinstance(store, SQLiteStore):
            return
        payload = {
            "hidden_hosts": sorted(self._hidden_hosts),
            "hosts": [
                self.hosts.get_config(h.id).model_dump(mode="json")
                for h in self.hosts.list_hosts()
            ],
        }
        await store.set_pack_state("app", "global", "server", "hosts", payload)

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
        return await self._handle_misc_command(cmd.type, p)

    async def _handle_gateway_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        gw = self._settings.gateway
        if kind == "cmd.gateway.update":
            apply_gateway_update(self._settings, p)
            await self._gateway.sync(self._settings, provider_key=self._provider_key)
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": not gw.last_error, "running": gw.running, "error": gw.last_error}
        if kind == "cmd.gateway.client.create":
            client = upsert_gateway_client(self._settings, p)
            if gw.enabled:
                await self._gateway.sync(self._settings, provider_key=self._provider_key)
            else:
                self._gateway.refresh_lan_urls(self._settings)
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True, "user": client.user, "token": client.token}
        if kind == "cmd.gateway.client.delete":
            user = str(p.get("user", "")).strip()
            gw.clients = [c for c in gw.clients if c.user != user]
            if gw.enabled:
                await self._gateway.sync(self._settings, provider_key=self._provider_key)
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True}
        if kind == "cmd.gateway.refresh_usage":
            self._gateway.sync_usage(self._settings)
            self._gateway.refresh_lan_urls(self._settings)
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True}
        raise ValueError(f"unsupported gateway command: {kind}")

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
            handle = self._require_handle(str(p.get("run_id", "")))
            if bool(p.get("approve", False)):
                handle.approve_and_resume(str(p.get("call_id", "")) or None)
            else:
                handle.reject_and_resume(str(p.get("reason", "rejected by user")))
            return {"ok": True}
        if kind == "cmd.human.respond":
            handle = self._require_handle(str(p.get("run_id", "")))
            handle.provide_human_input_and_resume(str(p.get("text", "")))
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
                # In-place resumes may replace the parent's original cancellation token.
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
        prompt = str(p.get("prompt", "")).strip()
        raw_attachments = p.get("attachments")
        att_list = raw_attachments if isinstance(raw_attachments, list) else []
        if not prompt and not att_list:
            raise ValueError("prompt or attachments required")
        thread_id = str(p.get("thread_id") or self.projection.snapshot.active_thread_id or new_id("thread"))
        thread = self.projection.snapshot.threads.get(thread_id)
        host_id = thread.host_id if thread else str(p.get("host_id") or self.projection.snapshot.active_host_id or "local")
        read_only = bool(p.get("read_only", False))
        active_harness = self._harness_for_host(
            host_id, workspace_override=thread.workspace if thread else None, read_only=read_only,
        )
        ws_path = active_harness.target.workspace if active_harness.target else "."
        snap_id = ""
        snap_backend = ""
        if active_harness.target is not None:
            try:
                snap_rec = await self.snapshots.create_snapshot(
                    active_harness.target, host_id=host_id, label=(prompt or "attachments")[:80]
                )
                snap_id = snap_rec.snapshot_id
                snap_backend = snap_rec.backend
            except Exception:
                snap_id = ""
                snap_backend = ""

        extra_parts, display_chips = await resolve_attachments(
            active_harness.target, att_list, resolve_upload=self.resolve_upload_path
        )
        prior_messages, mission, facts = collect_thread_context(
            self.projection.snapshot, self._fork_contexts, thread_id
        )
        effective_prompt = prompt or "Please inspect the attached context."
        active_mode: Literal["provider", "acp"] = "acp" if active_harness.is_acp else "provider"
        active_model = self._settings.active_model(active_mode)
        handle = self.supervisor.start(
            active_harness,
            effective_prompt,
            workspace_id=f"{host_id}:{ws_path}",
            read_only=read_only,
            parts=tuple(extra_parts),
            user_metadata={"display_prompt": prompt, "attachments": display_chips},
            prior_messages=prior_messages,
            thread_id=thread_id,
            metadata={
                "host_id": host_id,
                "workspace": ws_path,
                "read_only": read_only,
                "execution_mode": active_mode,
                "model": active_model,
            },
        )
        view = self.projection.register_run(
            handle.run_id,
            handle.state.thread_id,
            prompt=prompt,
            host_id=host_id,
            workspace=ws_path,
            execution_mode=active_mode,
            model=active_model,
            system_prompt=active_harness.system_prompt,
            tools=list(active_harness.tool_names()),
            checkpoint_snapshot_id=snap_id,
            checkpoint_backend=snap_backend,
        )
        if mission is not None:
            handle.state.pack_data["mission"] = mission.model_dump(mode="json")
            view.mission = mission.model_copy(deep=True)
        if active_harness.is_acp:
            prior_acp = self._thread_acp_sessions.get(handle.state.thread_id)
            if prior_acp is not None:
                prev_sid, prev_prof, prev_ws = prior_acp
                if prev_prof == self._settings.acp.profile and prev_ws == ws_path:
                    handle.state.pack_data["acp"] = {
                        "session_id": prev_sid,
                        "profile": prev_prof,
                        "thread_resume": True,
                    }
        handle.state.pinned_facts[:] = facts
        view.context.pinned_facts = list(facts)
        self._show_workspace(host_id, ws_path)
        await self._persist_thread_workspace(self.projection.snapshot.threads[handle.state.thread_id])
        if snap_id:
            await self.harness.store.set_pack_state(
                "run", handle.run_id, "server", "snapshot",
                {"snapshot_id": snap_id, "backend": snap_backend},
            )
        handle.add_done_callback(lambda _: self._schedule_reload_if_idle())
        await self._broadcast_snapshot()
        return {"ok": True, "run_id": handle.run_id, "thread_id": handle.state.thread_id, "snapshot_id": snap_id}

    async def _can_resume(self, view: RunView, status: str) -> bool:
        if status not in _RESUME_STATUSES or view.parent_run_id is not None:
            return False
        try:
            await load_recovery_state(self.harness.store, view.run_id)
        except ValueError:
            return False
        return True

    async def _resume_run(self, p: dict[str, Any]) -> dict[str, Any]:
        run_id = str(p.get("run_id", ""))
        view = self.projection.snapshot.runs[run_id]
        if view.status not in _RESUME_STATUSES:
            raise ValueError(f"cannot resume a {view.status} run")
        if view.parent_run_id is not None:
            raise ValueError("checkpoint resume for scoped child runs is not supported")
        metadata = await self.harness.store.get_pack_state("run", run_id, "server", "metadata")
        checkpoint = await self.harness.store.load_latest_checkpoint(run_id)
        if checkpoint is None:
            raise ValueError("run has no checkpoint")
        cp = checkpoint.state_snapshot
        meta = metadata[1] if metadata else {**cp.get("pack_data", {}).get("server_run", {}), **cp.get("metadata", {})}
        read_only = bool(meta.get("read_only", False))
        harness = self._harness_for_host(view.host_id, workspace_override=view.workspace, read_only=read_only)
        if (harness.target.workspace if harness.target else ".") != view.workspace:
            raise ValueError("the configured workspace no longer matches this checkpoint")
        handle = await self.supervisor.resume(
            harness, run_id, prompt=str(p.get("prompt") or ""),
            workspace_id=f"{view.host_id}:{view.workspace}", read_only=read_only,
        )
        handle.state.metadata["read_only"] = read_only
        handle.state.pinned_facts[:] = list(dict.fromkeys([*handle.state.pinned_facts, *view.context.pinned_facts]))
        handle.add_done_callback(lambda _: self._schedule_reload_if_idle())
        self.projection.select_thread(view.thread_id)
        thread = self.projection.snapshot.threads[view.thread_id]
        self._show_workspace(thread.host_id, thread.workspace)
        self.projection.snapshot.active_run_id = run_id
        await self._broadcast_snapshot()
        return {"ok": True, "run_id": run_id, "thread_id": view.thread_id}

    async def _fork_run(self, p: dict[str, Any]) -> dict[str, Any]:
        run_id = str(p.get("run_id", ""))
        source = self.projection.snapshot.runs[run_id]
        at_turn = int(p["at_turn"]) if p.get("at_turn") is not None else None
        if at_turn is not None and not 0 <= at_turn <= source.turn:
            raise ValueError("fork turn is outside the source run")
        history, mission, facts = collect_thread_context(
            self.projection.snapshot, self._fork_contexts, source.thread_id, before=run_id
        )
        prior = self.projection.snapshot.threads[source.thread_id].run_ids
        ids = prior[:prior.index(run_id)] if run_id in prior else prior[:]
        history.extend(extract_run_history(source, at_turn))
        if at_turn is None or at_turn == source.turn:
            mission = source.mission or mission
            facts = source.context.pinned_facts or facts
            ids.append(run_id)
        new_tid = new_id("thread")
        title = f"Fork of {run_id[:10]}"
        config = {"host_id": source.host_id, "workspace": source.workspace, "fork": {
            "run_ids": ids, "history": [[m.role, m.plain_text()] for m in history],
            "mission": mission.model_dump(mode="json") if mission else None, "facts": facts,
        }}
        if isinstance(self.harness.store, SQLiteStore):
            workspace_id = f"{source.host_id}:{source.workspace}"
            store = self.harness.store
            if not any(row["id"] == workspace_id for row in await store.list_workspaces()):
                await store.upsert_workspace(
                    workspace_id, name=source.workspace, root_path=source.workspace, host_id=source.host_id,
                )
            if not any(row["id"] == source.thread_id for row in await store.list_threads()):
                await store.upsert_thread(
                    source.thread_id, workspace_id=workspace_id,
                    title=self.projection.snapshot.threads[source.thread_id].title,
                )
            await self.harness.store.upsert_thread(
                new_tid, workspace_id=workspace_id, title=title,
                parent_thread_id=source.thread_id, config=config,
            )
        self._register_fork(new_tid, title, config, select=True)
        await self._broadcast_snapshot()
        return {"ok": True, "thread_id": new_tid, "forked_from": run_id}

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
        if kind == "cmd.thread.create":
            host_id = str(p.get("host_id") or self.projection.snapshot.active_host_id or "local")
            ws = str(p.get("workspace") or self.hosts.get_config(host_id).workspace)
            tid = new_id("thread")
            thread = self.projection.upsert_thread(
                tid,
                host_id=host_id,
                workspace=ws,
                title=str(p.get("title") or "New Session"),
                select=True,
            )
            self.projection.snapshot.active_run_id = ""
            self._show_workspace(host_id, ws)
            await self._persist_thread_workspace(thread)
            await self._broadcast_snapshot()
            return {"ok": True, "thread_id": tid}
        if kind == "cmd.thread.select":
            tid = str(p.get("thread_id", ""))
            run_id = str(p.get("run_id", ""))
            thread = self.projection.snapshot.threads[tid]
            if run_id and run_id not in thread.run_ids:
                raise ValueError(f"run {run_id} does not belong to thread {tid}")
            self.projection.select_thread(tid)
            if run_id:
                self.projection.snapshot.active_run_id = run_id
            self._show_workspace(thread.host_id, thread.workspace)
            await self._broadcast_snapshot()
            return {"ok": True, "thread_id": tid}
        if kind == "cmd.thread.rename":
            tid = str(p.get("thread_id", ""))
            title = str(p.get("title", "")).strip()
            self.projection.rename_thread(tid, title)
            await self._persist_thread_workspace(self.projection.snapshot.threads[tid])
            await self._broadcast_snapshot()
            return {"ok": True, "thread_id": tid, "title": title}
        if kind == "cmd.thread.delete":
            tid = str(p.get("thread_id", ""))
            self._fork_contexts.pop(tid, None)
            self.projection.delete_thread(tid)
            if isinstance(self.harness.store, SQLiteStore):
                await self.harness.store.delete_thread_and_runs(tid)
            active = self.projection.snapshot.threads.get(self.projection.snapshot.active_thread_id)
            if active is not None:
                self._show_workspace(active.host_id, active.workspace)
            await self._broadcast_snapshot()
            return {"ok": True}
        raise ValueError(f"unsupported thread command: {kind}")

    async def _handle_host_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        if kind == "cmd.host.switch":
            host_id = str(p.get("host_id", "local"))
            self.hosts.get_config(host_id)
            self.projection.set_active_host(host_id)
            await self._broadcast_snapshot()
            return {"ok": True, "active_host_id": host_id}
        if kind == "cmd.host.test":
            return await self._test_host(str(p.get("host_id") or self.projection.snapshot.active_host_id))
        if kind == "cmd.host.configure":
            return await self._configure_host_workspace(p)
        if kind == "cmd.host.upsert":
            return await self._upsert_ssh_host(p)
        if kind == "cmd.host.delete":
            return await self._delete_ssh_host(str(p.get("host_id") or ""))
        raise ValueError(f"unsupported host command: {kind}")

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
        store = self.harness.store
        if isinstance(store, SQLiteStore):
            workspace_id = f"{thread.host_id}:{thread.workspace}"
            await store.upsert_workspace(
                workspace_id, name=thread.workspace, root_path=thread.workspace, host_id=thread.host_id,
            )
            fork = self._fork_contexts.get(thread.thread_id)
            config = {"host_id": thread.host_id, "workspace": thread.workspace, "fork": fork} if fork is not None else None
            await store.upsert_thread(thread.thread_id, workspace_id=workspace_id, title=thread.title, config=config)

    async def _configure_host_workspace(self, p: dict[str, Any]) -> dict[str, Any]:
        host_id = str(p.get("host_id") or self.projection.snapshot.active_host_id or "local")
        workspace = str(p.get("workspace", "")).strip()
        if not workspace:
            raise ValueError("workspace path cannot be empty")
        old = self.hosts.get_config(host_id)
        if old.mode == "local":
            resolved = Path(workspace).expanduser().resolve()
            if not resolved.is_dir():
                raise ValueError(f"local directory does not exist: {resolved}")
            workspace = str(resolved)
        elif not workspace.startswith("/"):
            raise ValueError("remote SSH workspace must be an absolute POSIX path starting with '/'")
        updated = HostConfig(
            id=old.id,
            mode=old.mode,
            host=old.host,
            workspace=workspace,
            port=old.port,
            identity_file=old.identity_file,
            password=old.password,
            remote_python=old.remote_python,
        )
        self.hosts.register(updated)
        thread = self.projection.snapshot.threads.get(self.projection.snapshot.active_thread_id)
        if thread is not None and (thread.host_id == host_id or not thread.run_ids):
            thread.host_id, thread.workspace = host_id, workspace
            await self._persist_thread_workspace(thread)
            self._show_workspace(host_id, workspace)
        await self._persist_hosts_state()
        self.projection.set_hosts(self._host_views())
        await self._broadcast_snapshot()
        return {"ok": True, "host_id": host_id, "workspace": workspace}

    async def _upsert_ssh_host(self, p: dict[str, Any]) -> dict[str, Any]:
        raw_host = str(p.get("host", "")).strip()
        if not raw_host:
            raise ValueError("SSH host (e.g. root@192.168.1.10 or ~/.ssh/config alias) is required")
        raw_id = str(p.get("id") or p.get("host_id") or "").strip()
        host_id = raw_id if raw_id else f"ssh://{raw_host}"
        if host_id == "local":
            raise ValueError("cannot overwrite built-in 'local' host with SSH config")
        if not host_id.startswith("ssh://"):
            host_id = f"ssh://{host_id}"

        existing: HostConfig | None = None
        try:
            existing = self.hosts.get_config(host_id)
        except KeyError:
            existing = None

        workspace = str(p.get("workspace") or (existing.workspace if existing else "/")).strip() or "/"
        if not workspace.startswith("/"):
            raise ValueError("remote SSH workspace must start with '/'")

        raw_port = p.get("port")
        port: int | None = None
        if raw_port is not None and str(raw_port).strip() not in {"", "0"}:
            port = int(str(raw_port).strip())
        elif existing is not None and "port" not in p:
            port = existing.port

        identity_file = (
            str(p.get("identity_file", "")).strip()
            if "identity_file" in p
            else (existing.identity_file if existing else "")
        )
        if p.get("clear_password"):
            password = ""
        elif "password" in p and str(p.get("password", "")) != "":
            password = str(p.get("password", ""))
        else:
            password = existing.password if existing else ""

        cfg = HostConfig(
            id=host_id,
            mode="ssh_agentless",
            host=raw_host,
            workspace=workspace,
            port=port,
            identity_file=identity_file,
            password=password,
            remote_python=str(p.get("remote_python") or (existing.remote_python if existing else "python3")),
        )
        self._hidden_hosts.discard(host_id)
        self.hosts.register(cfg)
        self._host_harnesses.clear()
        await self._persist_hosts_state()

        if p.get("auto_test", True):
            res = await self._test_host(host_id)
            if res.get("ok") and p.get("select", True):
                self.projection.set_active_host(host_id)
                await self._broadcast_snapshot()
            return res

        self.projection.set_hosts(self._host_views())
        await self._broadcast_snapshot()
        return {"ok": True, "host_id": host_id}

    async def _delete_ssh_host(self, host_id: str) -> dict[str, Any]:
        if not host_id or host_id == "local":
            raise ValueError("cannot delete the built-in 'local' host")
        removed = await self.hosts.remove(host_id)
        self._hidden_hosts.add(host_id)
        self._host_probe_state.pop(host_id, None)
        self._host_harnesses.clear()
        if self.projection.snapshot.active_host_id == host_id:
            self.projection.set_active_host("local")
        await self._persist_hosts_state()
        self.projection.set_hosts(self._host_views())
        await self._broadcast_snapshot()
        return {"ok": True, "host_id": host_id, "removed": removed}

    def _invalidate_host_harnesses(self, host_id: str) -> None:
        for key in [k for k in self._host_harnesses if k[0] == host_id]:
            self._host_harnesses.pop(key, None)

    async def _test_host(self, host_id: str) -> dict[str, Any]:
        cfg = self.hosts.get_config(host_id)
        if cfg.mode == "local":
            self._host_probe_state[host_id] = (True, "", "")
            self.projection.set_hosts(self._host_views())
            await self._broadcast_snapshot()
            return {"ok": True, "host_id": host_id, "workspace": cfg.workspace}

        target = self.hosts.create_execution_target(host_id)
        if not isinstance(target, SSHTarget):
            self._host_probe_state[host_id] = (True, "", "")
            self.projection.set_hosts(self._host_views())
            await self._broadcast_snapshot()
            return {"ok": True, "host_id": host_id, "workspace": cfg.workspace}

        ok, home_dir, os_info, err = await target.probe(timeout=10.0)
        if ok:
            if cfg.workspace == "/" and home_dir.startswith("/"):
                self.hosts.register(
                    HostConfig(
                        id=cfg.id,
                        mode=cfg.mode,
                        host=cfg.host,
                        workspace=home_dir,
                        port=cfg.port,
                        identity_file=cfg.identity_file,
                        password=cfg.password,
                        remote_python=cfg.remote_python,
                    )
                )
                self._invalidate_host_harnesses(host_id)
                await self._persist_hosts_state()
            self._host_probe_state[host_id] = (True, os_info, "")
            self.projection.set_hosts(self._host_views())
            await self._broadcast_snapshot()
            return {"ok": True, "host_id": host_id, "workspace": home_dir, "os_info": os_info}

        self._host_probe_state[host_id] = (False, "", err)
        self.projection.set_hosts(self._host_views())
        await self._broadcast_snapshot()
        return {"ok": False, "host_id": host_id, "error": err}

    async def _handle_settings_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        if kind == "cmd.settings.test_provider":
            return await self._test_provider_settings(p)
        if kind == "cmd.settings.test_acp":
            return await self._test_acp_settings(p)
        if kind == "cmd.settings.update":
            return await self._update_settings_command(p)
        raise ValueError(f"unsupported settings command: {kind}")

    async def _test_provider_settings(self, p: dict[str, Any]) -> dict[str, Any]:
        result = await test_provider_into(
            self._settings, configured_key=self._provider_key, payload=p
        )
        self.projection.set_settings(self._settings)
        await self._broadcast_snapshot()
        return result

    async def _test_acp_settings(self, p: dict[str, Any]) -> dict[str, Any]:
        ws = self.hosts.get_config("local").workspace
        result = await probe_acp_into(self.acp_pool, self._settings.acp, workspace=ws, payload=p)
        self.projection.set_settings(self._settings)
        await self._broadcast_snapshot()
        return result

    async def _refresh_acp_quota(self) -> dict[str, Any]:
        acp = self._settings.acp
        ws = self.hosts.get_config("local").workspace
        profile = get_acp_profile(acp.profile)
        resolved_cmd = acp.command.strip() or profile.default_command
        await refresh_acp_quota_into(acp, command=resolved_cmd, env={}, cwd=ws)
        self.projection.set_settings(self._settings)
        await self._broadcast_snapshot()
        return {
            "ok": not acp.last_error,
            "quota_summary": acp.quota_summary,
            "buckets": [b.model_dump(mode="json") for b in acp.quota_buckets],
            "error": acp.last_error,
        }

    async def _update_settings_command(self, p: dict[str, Any]) -> dict[str, Any]:
        mode = p.get("execution_mode")
        if mode in {"provider", "acp"}:
            self._settings.execution_mode = mode

        prov = self._settings.provider
        raw_prov = p.get("provider")
        prov_payload: dict[str, Any] = raw_prov if isinstance(raw_prov, dict) else p
        old_kind = prov.kind
        old_url = prov.base_url
        old_model = prov.model
        current_key = self._configured_provider_key()
        if prov_payload.get("kind") in {"openai", "anthropic", "antigravity", "gateway"}:
            prov.kind = prov_payload["kind"]
        if prov_payload.get("base_url"):
            prov.base_url = str(prov_payload["base_url"]).strip()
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
            self._settings.custom_system_prompt = str(p["custom_system_prompt"])

        raw_acp = p.get("acp")
        if isinstance(raw_acp, dict):
            apply_acp_payload(self._settings.acp, raw_acp)
            self._host_harnesses.clear()

        key = (
            (str(prov_payload["api_key"] or "").strip() or None)
            if "api_key" in prov_payload
            else current_key
        )
        self._apply_provider_settings(prov, key)
        self._rebuild_root_harness_if_needed()
        if old_kind != prov.kind or old_url != prov.base_url or current_key != key:
            prov.available_models = []
        if self._settings.execution_mode == "provider" and (not prov.available_models or p.get("refresh_models") is True):
            await self._probe_provider(broadcast=False)
        elif self._settings.execution_mode == "acp" and (
            not self._settings.acp.model_catalog or not self._settings.acp.healthy
        ):
            self._schedule_acp_probe()
        await self._persist_settings()
        self.projection.set_settings(self._settings)
        await self._broadcast_snapshot()
        return {"ok": True}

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
        if kind == "cmd.mcp.upsert":
            srv = MCPServerView.model_validate(p)
            existing = [s for s in self._settings.mcp_servers if s.name != srv.name]
            existing.append(srv)
            self._settings.mcp_servers = existing
            self.mcp_gateway = await rebuild_mcp_gateway(self.mcp_gateway, self._settings)
            self._host_harnesses.clear()
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True, "server": srv.name}
        if kind == "cmd.mcp.delete":
            name = str(p.get("name", "")).strip()
            self._settings.mcp_servers = [s for s in self._settings.mcp_servers if s.name != name]
            self.mcp_gateway = await rebuild_mcp_gateway(self.mcp_gateway, self._settings)
            self._host_harnesses.clear()
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True}
        if kind == "cmd.mcp.test":
            name = str(p.get("name", "")).strip()
            target_srv = next((s for s in self._settings.mcp_servers if s.name == name), None)
            if target_srv is None:
                raise KeyError(f"unknown MCP server: {name}")
            await self.mcp_gateway.connect_server(target_srv.name, to_mcp_spec(target_srv))
            sync_mcp_health(self.mcp_gateway, self._settings)
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": target_srv.health == "online", "health": target_srv.health, "error": target_srv.error}
        if kind == "cmd.mcp.import_json":
            raw_json = str(p.get("json", ""))
            imported = parse_mcp_json_import(raw_json)
            by_name = {s.name: s for s in self._settings.mcp_servers}
            for item in imported:
                by_name[item.name] = item
            self._settings.mcp_servers = list(by_name.values())
            self.mcp_gateway = await rebuild_mcp_gateway(self.mcp_gateway, self._settings)
            self._host_harnesses.clear()
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True, "imported": [s.name for s in imported]}
        raise ValueError(f"unsupported mcp command: {kind}")

    async def _handle_skills_command(self, kind: str, p: dict[str, Any]) -> dict[str, Any]:
        if kind == "cmd.skills.add_path":
            raw = str(p.get("path", "")).strip()
            if not raw:
                raise ValueError("skill path cannot be empty")
            resolved = str(Path(raw).expanduser().resolve())
            if not Path(resolved).exists():
                raise ValueError(f"skill path does not exist: {resolved}")
            if resolved not in self._settings.skill_paths:
                self._settings.skill_paths.append(resolved)
            refresh_skills_view(self._settings)
            self._host_harnesses.clear()
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True, "skill_count": len(self._settings.skills)}
        if kind == "cmd.skills.remove_path":
            raw = str(p.get("path", "")).strip()
            self._settings.skill_paths = [x for x in self._settings.skill_paths if x != raw]
            refresh_skills_view(self._settings)
            self._host_harnesses.clear()
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True}
        if kind == "cmd.skills.toggle":
            name = str(p.get("name", "")).strip()
            for sk in self._settings.skills:
                if sk.name == name:
                    if "enabled" in p:
                        sk.enabled = bool(p["enabled"])
                    if "preload" in p:
                        sk.preload = bool(p["preload"])
                    break
            self._host_harnesses.clear()
            await self._persist_settings()
            self.projection.set_settings(self._settings)
            await self._broadcast_snapshot()
            return {"ok": True}
        raise ValueError(f"unsupported skills command: {kind}")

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

    def _advertised_acp_tools(self, workspace: str, *, read_only: bool) -> tuple[str, ...]:
        acp = self._settings.acp
        pol = self._settings.policy
        if not acp.expose_nanotask_mcp or acp.mcp_tool_scope == "none":
            return ()
        resolved = Path(workspace).resolve()
        is_git = (resolved / ".git").exists() or any((p / ".git").exists() for p in resolved.parents)
        return expected_bridge_tool_names(
            scope=acp.mcp_tool_scope,
            read_only=read_only,
            has_remote_hosts=len(self.hosts.list_hosts()) > 1,
            is_git_repo=is_git,
            self_dev_enabled=pol.self_dev_enabled,
            has_hub_url=bool(self._hub_url),
            deny_tools=pol.deny_tools,
        )

    def _rebuild_root_harness_if_needed(self, *, force: bool = False) -> None:
        if self._is_custom_injected_harness():
            return
        want_acp = self._settings.execution_mode == "acp"
        if not force and want_acp == self.harness.is_acp and not want_acp:
            return
        old_target = self.harness.target
        ws = old_target.workspace if old_target else self.hosts.get_config("local").workspace
        self.harness.event_bus.remove_listener(self._on_run_event)
        if want_acp:
            acp = self._settings.acp
            pol = self._settings.policy
            self.harness = acp_harness(
                ws,
                profile_id=acp.profile,
                command=acp.command,
                extra_args=tuple(acp.args),
                model=acp.model,
                effort=acp.effort,
                auto_compact_override=acp.auto_compact_override,
                mcp_servers=self._build_acp_mcp_servers(ws, read_only=False),
                advertised_tools=self._advertised_acp_tools(ws, read_only=False),
                permission_mode=acp.permission_mode,
                ask_tools=pol.ask_tools,
                deny_tools=pol.deny_tools,
                self_dev_enabled=pol.self_dev_enabled,
                context_window_tokens=pol.context_window_tokens,
                custom_system_prompt=self._settings.custom_system_prompt,
                skill_paths=enabled_skill_paths(self._settings),
                preloaded_skill_bodies=load_preloaded_skill_bodies(self._settings),
                host_directory=self._host_directory if len(self.hosts.list_hosts()) > 1 else None,
                pool=self.acp_pool,
                store=self.harness.store,
                target=old_target,
            )
        else:
            pol = self._settings.policy
            self.harness = coding_harness(
                ws,
                provider=self._ensure_provider(),
                target=old_target,
                store=self.harness.store,
                budget=RunBudget(
                    max_turns=pol.max_turns,
                    max_seconds=pol.max_seconds,
                    context_window_tokens=pol.context_window_tokens,
                ),
                mcp_gateway=self.mcp_gateway if self._settings.mcp_servers else None,
                skill_paths=enabled_skill_paths(self._settings),
                preloaded_skill_bodies=load_preloaded_skill_bodies(self._settings),
                custom_system_prompt=self._settings.custom_system_prompt,
                exec_policy=pol.default_exec_policy,
                ask_tools=pol.ask_tools,
                deny_tools=pol.deny_tools,
                redact_secrets=pol.redact_secrets,
                media_retention_turns=pol.media_retention_turns,
                process_manager=self.processes,
                host_directory=self._host_directory if len(self.hosts.list_hosts()) > 1 else None,
                exec_recorder=self._host_directory if len(self.hosts.list_hosts()) > 1 else None,
                subagent_registry=self.subagents,
                child_event_listener=self._on_run_event,
                on_child_handle=self._on_child_handle,
                selfdev_manager=self._selfdev_manager_for("local", ws),
                self_dev_enabled=pol.self_dev_enabled,
                on_selfdev_reload=self.request_supervised_reload if pol.self_dev_enabled else None,
            )
        self.harness.event_bus.add_listener(self._on_run_event)
        self._host_harnesses.clear()

    def _build_acp_mcp_servers(self, workspace: str, *, read_only: bool) -> tuple[McpServerStdio, ...]:
        servers: list[McpServerStdio] = []
        acp = self._settings.acp
        pol = self._settings.policy
        if acp.expose_nanotask_mcp and acp.mcp_tool_scope != "none":
            args = [
                "-m",
                "nanotask",
                "mcp-bridge",
                "--workspace",
                workspace,
                "--scope",
                acp.mcp_tool_scope,
            ]
            if read_only:
                args.append("--read-only")
            if isinstance(self.harness.store, SQLiteStore) and self.harness.store.path != ":memory:":
                args.extend(["--db", self.harness.store.path])
            if self._hub_url:
                args.extend(["--hub-url", self._hub_url])
            for tool_name in pol.deny_tools:
                args.extend(["--deny-tool", tool_name])
            if not pol.redact_secrets:
                args.append("--no-redact-secrets")
            if not pol.self_dev_enabled:
                args.append("--no-self-dev")
            env_vars = [McpEnvVar(name="NANOTASK_HUB_TOKEN", value=self._hub_token)] if self._hub_token else []
            servers.append(McpServerStdio(name="nanotask", command=sys.executable, args=args, env=env_vars))

        for srv in self._settings.mcp_servers:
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
            # For unit tests injecting a custom Harness without live coding_harness rebuild
            base_workspace = self.harness.target.workspace if self.harness.target else "."
            if (host_id == "local" and not read_only and self._is_custom_injected_harness()
                    and (workspace_override is None or workspace == base_workspace)):
                return self.harness
            target = self.hosts.create_execution_target(host_id, workspace=workspace)
            pol = self._settings.policy
            budget = RunBudget(
                max_turns=pol.max_turns,
                max_seconds=pol.max_seconds,
                context_window_tokens=pol.context_window_tokens,
            )
            ask_tools = list(pol.ask_tools)
            if pol.self_dev_enabled and pol.self_dev_require_approval and "selfdev_reload" not in ask_tools:
                ask_tools.append("selfdev_reload")
            has_remote_hosts = len(self.hosts.list_hosts()) > 1
            if self._settings.execution_mode == "acp":
                acp = self._settings.acp
                built = acp_harness(
                    target.workspace,
                    profile_id=acp.profile,
                    command=acp.command,
                    extra_args=tuple(acp.args),
                    model=acp.model,
                    effort=acp.effort,
                    auto_compact_override=acp.auto_compact_override,
                    mcp_servers=self._build_acp_mcp_servers(target.workspace, read_only=read_only),
                    advertised_tools=self._advertised_acp_tools(target.workspace, read_only=read_only),
                    permission_mode=acp.permission_mode,
                    ask_tools=ask_tools,
                    deny_tools=pol.deny_tools,
                    self_dev_enabled=pol.self_dev_enabled,
                    context_window_tokens=pol.context_window_tokens,
                    custom_system_prompt=self._settings.custom_system_prompt,
                    skill_paths=enabled_skill_paths(self._settings),
                    preloaded_skill_bodies=load_preloaded_skill_bodies(self._settings),
                    host_directory=self._host_directory if has_remote_hosts else None,
                    read_only=read_only,
                    pool=self.acp_pool,
                    store=self.harness.store,
                    target=target,
                )
            else:
                built = coding_harness(
                    target.workspace,
                    provider=self._ensure_provider(),
                    target=target,
                    store=self.harness.store,
                    budget=budget,
                    read_only=read_only,
                    mcp_gateway=self.mcp_gateway if self._settings.mcp_servers else None,
                    skill_paths=enabled_skill_paths(self._settings),
                    preloaded_skill_bodies=load_preloaded_skill_bodies(self._settings),
                    custom_system_prompt=self._settings.custom_system_prompt,
                    exec_policy=pol.default_exec_policy,
                    ask_tools=ask_tools,
                    deny_tools=pol.deny_tools,
                    redact_secrets=pol.redact_secrets,
                    media_retention_turns=pol.media_retention_turns,
                    process_manager=self.processes,
                    host_directory=self._host_directory if has_remote_hosts else None,
                    exec_recorder=self._host_directory if has_remote_hosts else None,
                    subagent_registry=self.subagents,
                    child_event_listener=self._on_run_event,
                    on_child_handle=self._on_child_handle,
                    selfdev_manager=self._selfdev_manager_for(host_id, target.workspace),
                    self_dev_enabled=pol.self_dev_enabled,
                    on_selfdev_reload=self.request_supervised_reload if pol.self_dev_enabled else None,
                )
        if built.event_bus is not self.harness.event_bus:
            built.event_bus.add_listener(self._on_run_event)
        built.set_context_window(self._settings.policy.context_window_tokens)
        self._host_harnesses[cache_key] = built
        return built

    def _is_custom_injected_harness(self) -> bool:
        """Preserve custom test/SDK harnesses that aren't backed by default coding_harness."""
        return (
            self.harness.profile_name != "default"
            or (
                self.harness.target is None
                and not self._settings.mcp_servers
                and not self._settings.skill_paths
                and not self._settings.custom_system_prompt
            )
        )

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

    def _selfdev_manager_for(self, host_id: str, workspace: str) -> SelfDevManager | None:
        if host_id != "local":
            return None
        resolved = Path(workspace).resolve()
        if not (resolved / ".git").exists() and not any((p / ".git").exists() for p in resolved.parents):
            return None
        key = (host_id, str(resolved))
        mgr = self._selfdev_managers.get(key)
        if mgr is None:
            mgr = SelfDevManager(str(resolved))
            self._selfdev_managers[key] = mgr
        return mgr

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
        await self.supervisor.close()
        await self.subagents.close_all()
        await self.processes.close()
        await self._gateway.close()
        await self.mcp_gateway.close()
        await self.acp_pool.close_all()
        await self.hosts.close()

