"""SQLite run/thread hydration and run lifecycle (start/resume/fork) helpers for ControlPlaneHub."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, cast

from nanotask.app.recovery import load_recovery_state
from nanotask.core import new_id
from nanotask.server.attachments_ops import resolve_attachments
from nanotask.server.protocol import MissionView, RunView
from nanotask.server.thread_ops import collect_thread_context, extract_run_history
from nanotask.storage import SQLiteStore

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub

RESUME_STATUSES = {"interrupted", "failed", "cancelled"}


async def can_resume_run(hub: ControlPlaneHub, view: RunView, status: str) -> bool:
    if status not in RESUME_STATUSES or view.parent_run_id is not None:
        return False
    try:
        await load_recovery_state(hub.harness.store, view.run_id)
    except ValueError:
        return False
    return True


async def hydrate_threads_and_runs(
    hub: ControlPlaneHub, store: SQLiteStore, *, max_runs: int
) -> None:
    workspaces = {row["id"]: row for row in await store.list_workspaces()}
    for thread_row in await store.list_threads():
        config = thread_row["config"]
        workspace = workspaces[thread_row["workspace_id"]]
        hub.projection.upsert_thread(
            thread_row["id"],
            host_id=workspace["host_id"],
            workspace=workspace["root_path"],
            title=thread_row["title"],
            select=False,
        )
        if "fork" in config:
            hub._register_fork(str(thread_row["id"]), str(thread_row["title"]), config, select=False)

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
            meta.get("execution_mode")
            if meta.get("execution_mode") in {"provider", "acp"}
            else hub._settings.execution_mode,
        )
        view = hub.projection.register_run(
            rid,
            tid,
            parent_run_id=row.get("parent_run_id"),
            host_id=str(meta.get("host_id", "local")),
            workspace=str(meta.get("workspace", hub.harness.target.workspace if hub.harness.target else ".")),
            role=str(meta.get("role", "")),
            background=bool(meta.get("background", False)),
            execution_mode=run_mode,
            model=str(meta.get("model") or hub._settings.active_model(run_mode)),
            system_prompt=hub.harness.system_prompt,
            tools=list(hub.harness.tool_names()) if (run_mode == "acp") == hub.harness.is_acp else [],
            checkpoint_snapshot_id=snap_id,
            checkpoint_backend=snap_backend,
        )
        events = await store.list_events(rid)
        hub.projection.apply_events(events)
        acp_meta = pack_data.get("acp")
        if isinstance(acp_meta, dict) and acp_meta.get("session_id"):
            hub._thread_acp_sessions[tid] = (
                str(acp_meta["session_id"]),
                str(acp_meta.get("profile") or hub._settings.acp.profile),
                view.workspace,
            )
        if view.mission is None and (mission := pack_data.get("mission")):
            view.mission = MissionView.model_validate(mission)
        pins = await store.get_pack_state("run", rid, "server", "ui_pins")
        view.context.pinned_facts = list(dict.fromkeys([
            *cp_data.get("pinned_facts", []),
            *view.context.pinned_facts,
            *(pins[1].get("facts", []) if pins else []),
        ]))
        view.status = str(row["status"])
        view.can_resume = await can_resume_run(hub, view, view.status)
        view.outcome = row.get("outcome")
        view.error = row.get("error") or view.error
        if view.status in {"completed", "failed", "cancelled", "interrupted"}:
            if row.get("final_text"):
                view.final_text = str(row["final_text"])

    active = hub.projection.snapshot.threads.get(hub.projection.snapshot.active_thread_id)
    if active is not None:
        hub._show_workspace(active.host_id, active.workspace)


async def start_run(hub: ControlPlaneHub, p: dict[str, Any]) -> dict[str, Any]:
    prompt = str(p.get("prompt", "")).strip()
    raw_attachments = p.get("attachments")
    att_list = raw_attachments if isinstance(raw_attachments, list) else []
    if not prompt and not att_list:
        raise ValueError("prompt or attachments required")
    thread_id = str(p.get("thread_id") or hub.projection.snapshot.active_thread_id or new_id("thread"))
    thread = hub.projection.snapshot.threads.get(thread_id)
    host_id = thread.host_id if thread else str(p.get("host_id") or hub.projection.snapshot.active_host_id or "local")
    read_only = bool(p.get("read_only", False))
    active_harness = hub._harness_for_host(
        host_id, workspace_override=thread.workspace if thread else None, read_only=read_only,
    )
    ws_path = active_harness.target.workspace if active_harness.target else "."
    snap_id = ""
    snap_backend = ""
    if active_harness.target is not None:
        try:
            snap_rec = await hub.snapshots.create_snapshot(
                active_harness.target, host_id=host_id, label=(prompt or "attachments")[:80]
            )
            snap_id = snap_rec.snapshot_id
            snap_backend = snap_rec.backend
        except Exception:
            snap_id = ""
            snap_backend = ""

    extra_parts, display_chips = await resolve_attachments(
        active_harness.target, att_list, resolve_upload=hub.resolve_upload_path
    )
    prior_messages, mission, facts = collect_thread_context(
        hub.projection.snapshot, hub._fork_contexts, thread_id
    )
    effective_prompt = prompt or "Please inspect the attached context."
    active_mode: Literal["provider", "acp"] = "acp" if active_harness.is_acp else "provider"
    active_model = hub._settings.active_model(active_mode)
    handle = hub.supervisor.start(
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
    view = hub.projection.register_run(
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
        prior_acp = hub._thread_acp_sessions.get(handle.state.thread_id)
        if prior_acp is not None:
            prev_sid, prev_prof, prev_ws = prior_acp
            if prev_prof == hub._settings.acp.profile and prev_ws == ws_path:
                handle.state.pack_data["acp"] = {
                    "session_id": prev_sid,
                    "profile": prev_prof,
                    "thread_resume": True,
                }
    handle.state.pinned_facts[:] = facts
    view.context.pinned_facts = list(facts)
    hub._show_workspace(host_id, ws_path)
    await hub._persist_thread_workspace(hub.projection.snapshot.threads[handle.state.thread_id])
    if snap_id:
        await hub.harness.store.set_pack_state(
            "run", handle.run_id, "server", "snapshot",
            {"snapshot_id": snap_id, "backend": snap_backend},
        )
    handle.add_done_callback(lambda _: hub._schedule_reload_if_idle())
    await hub._broadcast_snapshot()
    return {"ok": True, "run_id": handle.run_id, "thread_id": handle.state.thread_id, "snapshot_id": snap_id}


async def resume_run(
    hub: ControlPlaneHub,
    p: dict[str, Any],
    *,
    allowed_statuses: set[str] | None = None,
    reset_guardrails: bool = False,
) -> dict[str, Any]:
    run_id = str(p.get("run_id", ""))
    view = hub.projection.snapshot.runs[run_id]
    valid = allowed_statuses if allowed_statuses is not None else RESUME_STATUSES
    if view.status not in valid:
        raise ValueError(f"cannot resume a {view.status} run")
    if view.parent_run_id is not None:
        raise ValueError("checkpoint resume for scoped child runs is not supported")
    metadata = await hub.harness.store.get_pack_state("run", run_id, "server", "metadata")
    checkpoint = await hub.harness.store.load_latest_checkpoint(run_id)
    if checkpoint is None:
        raise ValueError("run has no checkpoint")
    cp = checkpoint.state_snapshot
    meta = metadata[1] if metadata else {**cp.get("pack_data", {}).get("server_run", {}), **cp.get("metadata", {})}
    read_only = bool(meta.get("read_only", False))
    harness = hub._harness_for_host(view.host_id, workspace_override=view.workspace, read_only=read_only)
    if (harness.target.workspace if harness.target else ".") != view.workspace:
        raise ValueError("the configured workspace no longer matches this checkpoint")
    handle = await hub.supervisor.resume(
        harness, run_id, prompt=str(p.get("prompt") or ""),
        workspace_id=f"{view.host_id}:{view.workspace}", read_only=read_only,
    )
    if reset_guardrails:
        reset_guardrails_streak(handle.state)
    handle.state.metadata["read_only"] = read_only
    handle.state.pinned_facts[:] = list(dict.fromkeys([*handle.state.pinned_facts, *view.context.pinned_facts]))
    handle.add_done_callback(lambda _: hub._schedule_reload_if_idle())
    hub.projection.select_thread(view.thread_id)
    thread = hub.projection.snapshot.threads[view.thread_id]
    hub._show_workspace(thread.host_id, thread.workspace)
    hub.projection.snapshot.active_run_id = run_id
    await hub._broadcast_snapshot()
    return {"ok": True, "run_id": run_id, "thread_id": view.thread_id}


async def fork_run(hub: ControlPlaneHub, p: dict[str, Any]) -> dict[str, Any]:
    run_id = str(p.get("run_id", ""))
    source = hub.projection.snapshot.runs[run_id]
    at_turn = int(p["at_turn"]) if p.get("at_turn") is not None else None
    if at_turn is not None and not 0 <= at_turn <= source.turn:
        raise ValueError("fork turn is outside the source run")
    history, mission, facts = collect_thread_context(
        hub.projection.snapshot, hub._fork_contexts, source.thread_id, before=run_id
    )
    prior = hub.projection.snapshot.threads[source.thread_id].run_ids
    ids = prior[:prior.index(run_id)] if run_id in prior else prior[:]
    history.extend(extract_run_history(source, at_turn))
    if at_turn is None or at_turn == source.turn:
        mission = source.mission or mission
        facts = source.context.pinned_facts or facts
        ids.append(run_id)
    new_tid = new_id("thread")
    title = f"Fork of {run_id[:10]}"
    config = {
        "host_id": source.host_id,
        "workspace": source.workspace,
        "fork": {
            "run_ids": ids,
            "history": [[m.role, m.plain_text()] for m in history],
            "mission": mission.model_dump(mode="json") if mission else None,
            "facts": facts,
        },
    }
    if isinstance(hub.harness.store, SQLiteStore):
        workspace_id = f"{source.host_id}:{source.workspace}"
        store = hub.harness.store
        if not any(row["id"] == workspace_id for row in await store.list_workspaces()):
            await store.upsert_workspace(
                workspace_id, name=source.workspace, root_path=source.workspace, host_id=source.host_id,
            )
        if not any(row["id"] == source.thread_id for row in await store.list_threads()):
            await store.upsert_thread(
                source.thread_id, workspace_id=workspace_id,
                title=hub.projection.snapshot.threads[source.thread_id].title,
            )
        await store.upsert_thread(
            new_tid, workspace_id=workspace_id, title=title,
            parent_thread_id=source.thread_id, config=config,
        )
    hub._register_fork(new_tid, title, config, select=True)
    await hub._broadcast_snapshot()
    return {"ok": True, "thread_id": new_tid, "forked_from": run_id}


def reset_guardrails_streak(state: Any) -> None:
    tracker = state.pack_data.get("guardrails") if hasattr(state, "pack_data") else None
    if isinstance(tracker, dict):
        tracker["error_streak"] = 0
        tracker["repeat_count"] = 0
        tracker["last_error_turn"] = 0
