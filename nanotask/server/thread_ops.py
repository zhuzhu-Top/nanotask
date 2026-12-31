"""Thread history extraction and fork-context assembly helpers for ControlPlaneHub."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nanotask.core import Message, new_id
from nanotask.server.protocol import MissionView, RunView, ThreadView, UIStateSnapshot
from nanotask.storage import SQLiteStore

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub


def extract_run_history(run: RunView, at_turn: int | None = None) -> list[Message]:
    if at_turn is not None:
        return [
            Message.user(item.text, turn=0)
            if item.role == "user"
            else Message.assistant(
                f"[{item.tool_name}] {item.text[:300]}" if item.role == "tool" else item.text,
                turn=0,
            )
            for item in run.timeline
            if item.turn <= at_turn and item.text and item.role in {"user", "assistant", "tool"}
        ]
    if run.status in {"completed", "interrupted"} and run.final_text:
        history = [Message.user(run.user_prompt, turn=0)] if run.user_prompt else []
        text = run.final_text if run.status == "completed" else f"[interrupted at turn {run.turn}] {run.final_text}"
        return [*history, Message.assistant(text, turn=0)]
    return []


def collect_thread_context(
    snapshot: UIStateSnapshot,
    fork_contexts: dict[str, dict[str, Any]],
    thread_id: str,
    *,
    before: str | None = None,
) -> tuple[list[Message], MissionView | None, list[str]]:
    thread = snapshot.threads.get(thread_id)
    if thread is None:
        return [], None, []
    fork = fork_contexts.get(thread_id, {})
    inherited = set(fork.get("run_ids", []))
    if before in inherited:
        fork = {}
        inherited = set()
    history = [
        Message.user(text, turn=0) if role == "user" else Message.assistant(text, turn=0)
        for role, text in fork.get("history", [])
    ]
    mission = MissionView.model_validate(fork["mission"]) if fork.get("mission") else None
    facts: list[str] = list(fork.get("facts", []))
    for rid in thread.run_ids:
        if rid == before:
            break
        if rid in inherited:
            continue
        run = snapshot.runs.get(rid)
        if run is None:
            continue
        history.extend(extract_run_history(run))
        mission = run.mission or mission
        facts = run.context.pinned_facts or facts
    return history, mission, list(facts)


async def handle_thread_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.thread.create":
        host_id = str(p.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        ws = str(p.get("workspace") or hub.hosts.get_config(host_id).workspace)
        tid = new_id("thread")
        thread = hub.projection.upsert_thread(
            tid,
            host_id=host_id,
            workspace=ws,
            title=str(p.get("title") or "New Session"),
            select=True,
        )
        hub.projection.snapshot.active_run_id = ""
        hub._show_workspace(host_id, ws)
        await persist_thread_workspace(hub, thread)
        await hub._broadcast_snapshot()
        return {"ok": True, "thread_id": tid}
    if kind == "cmd.thread.select":
        tid = str(p.get("thread_id", ""))
        run_id = str(p.get("run_id", ""))
        thread = hub.projection.snapshot.threads[tid]
        if run_id and run_id not in thread.run_ids:
            raise ValueError(f"run {run_id} does not belong to thread {tid}")
        hub.projection.select_thread(tid)
        if run_id:
            hub.projection.snapshot.active_run_id = run_id
        hub._show_workspace(thread.host_id, thread.workspace)
        await hub._broadcast_snapshot()
        return {"ok": True, "thread_id": tid}
    if kind == "cmd.thread.rename":
        tid = str(p.get("thread_id", ""))
        title = str(p.get("title", "")).strip()
        hub.projection.rename_thread(tid, title)
        await persist_thread_workspace(hub, hub.projection.snapshot.threads[tid])
        await hub._broadcast_snapshot()
        return {"ok": True, "thread_id": tid, "title": title}
    if kind == "cmd.thread.delete":
        tid = str(p.get("thread_id", ""))
        hub._fork_contexts.pop(tid, None)
        hub.projection.delete_thread(tid)
        if isinstance(hub.harness.store, SQLiteStore):
            await hub.harness.store.delete_thread_and_runs(tid)
        active = hub.projection.snapshot.threads.get(hub.projection.snapshot.active_thread_id)
        if active is not None:
            hub._show_workspace(active.host_id, active.workspace)
        await hub._broadcast_snapshot()
        return {"ok": True}
    raise ValueError(f"unsupported thread command: {kind}")


async def persist_thread_workspace(hub: ControlPlaneHub, thread: ThreadView) -> None:
    store = hub.harness.store
    if isinstance(store, SQLiteStore):
        workspace_id = f"{thread.host_id}:{thread.workspace}"
        await store.upsert_workspace(
            workspace_id, name=thread.workspace, root_path=thread.workspace, host_id=thread.host_id,
        )
        fork = hub._fork_contexts.get(thread.thread_id)
        config = {"host_id": thread.host_id, "workspace": thread.workspace, "fork": fork} if fork is not None else None
        await store.upsert_thread(thread.thread_id, workspace_id=workspace_id, title=thread.title, config=config)
