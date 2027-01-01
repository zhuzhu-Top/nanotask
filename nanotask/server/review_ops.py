"""Zero-pollution Side-Review pause, isolated discussion, and 3-exit resolution (keep / steer / rewind)."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, Any

from nanotask.core import EventKind, Message, Provider, ReplayProvider, new_id, utc_now_iso
from nanotask.server.observer import clone_observer_provider
from nanotask.server.protocol import (
    ObserverReportView,
    RunView,
    SideReviewMessageView,
    SideReviewView,
)
from nanotask.server.run_ops import fork_run, resume_run
from nanotask.storage import normalize_graph_scope

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub

_SIDE_REVIEW_SYSTEM_PROMPT = (
    "你是 NanoTask 的「旁路审查助手」。用户刚才暂停了执行中的主任务，想和你单独讨论执行 Agent 的做法、"
    "方案外决策或更好的替代方案。\n"
    "请使用简体中文直接、客观地剖析利弊并回答用户问题。\n"
    "注意：当前这段对话完全在隔离旁路中进行，不会进入主 Agent 的上下文；只有当用户最后决定修改方向时，"
    "才会将结论提炼成一条精简指令注入主任务。"
)

_DISTILL_SYSTEM_PROMPT = (
    "把以下用户与旁路审查助手的讨论，提炼成一条直接发给执行 Agent 的高密度简体中文修正指令（50~150字）。\n"
    "要求：只保留最终定下的方案决策、约束与具体文件/步骤要求，去掉寒暄和纠结过程，直接输出指令正文。"
)


def _review_context_block(run: RunView) -> str:
    parts = [f"【主任务原始要求】\n{run.user_prompt or '(无)'}"]
    if run.observer and run.observer.current_action:
        obs = run.observer
        obs_lines = [f"当前动作: {obs.current_action}"]
        if obs.decisions_and_deviations:
            obs_lines.append("决策与偏差:\n" + "\n".join(f"- {d}" for d in obs.decisions_and_deviations))
        if obs.file_intents:
            obs_lines.append("涉及文件:\n" + "\n".join(f"- {f}" for f in obs.file_intents))
        if obs.risk_note:
            obs_lines.append(f"风险提示: {obs.risk_note}")
        parts.append("【最新旁观简报】\n" + "\n".join(obs_lines))

    recent_entries = run.timeline[-10:]
    if recent_entries:
        trail: list[str] = []
        for entry in recent_entries:
            if entry.role == "assistant" and (entry.reasoning_summary or entry.text):
                snippet = (entry.text or entry.reasoning_summary)[:500]
                trail.append(f"[Turn {entry.turn} Assistant] {snippet}")
            elif entry.role == "tool":
                trail.append(f"[Turn {entry.turn} Tool:{entry.tool_name}] {entry.text[:350]}")
        if trail:
            parts.append("【暂停前最近操作轨迹】\n" + "\n".join(trail))
    return "\n\n".join(parts)


async def _wait_for_pause(hub: ControlPlaneHub, run_id: str, timeout: float = 2.5) -> bool:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        handle = hub.supervisor.get(run_id)
        if handle is None or handle.done or handle.status.value in {"need_human", "cancelled", "completed", "failed", "interrupted"}:
            return True
        await asyncio.sleep(0.08)
    return False


async def _pause_run_for_review(hub: ControlPlaneHub, run_id: str) -> RunView:
    run = hub.projection.snapshot.runs.get(run_id)
    if run is None:
        raise KeyError(f"unknown run_id: {run_id}")

    handle = hub.supervisor.get(run_id)
    if handle is not None and not handle.done:
        has_running_tool = any(tc.status == "running" for tc in run.tool_calls)
        if has_running_tool:
            handle.state.metadata["pause_requested"] = True
            settled = await _wait_for_pause(hub, run_id, timeout=2.5)
            if not settled:
                hub.supervisor.cancel(run_id, reason="paused for side review")
                hub.subagents.cancel_children(run_id, "paused for side review")
                await _wait_for_pause(hub, run_id, timeout=2.0)
        else:
            hub.supervisor.cancel(run_id, reason="paused for side review")
            hub.subagents.cancel_children(run_id, "paused for side review")
            await _wait_for_pause(hub, run_id, timeout=2.0)

    refreshed = hub.projection.snapshot.runs[run_id]
    existing = refreshed.side_review
    if existing is not None and existing.status in {"active", "thinking"}:
        return refreshed

    review = SideReviewView(
        review_id=new_id("rev"),
        run_id=run_id,
        thread_id=refreshed.thread_id,
        paused_at_turn=refreshed.turn,
        status="active",
        model=hub._settings.active_model(),
        messages=list(existing.messages) if existing else [],
    )
    await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, review.model_dump(mode="json"))
    return refreshed


async def _run_review_chat(hub: ControlPlaneHub, p: dict[str, Any]) -> dict[str, Any]:
    run_id = str(p.get("run_id", ""))
    user_text = str(p.get("text", "")).strip()
    if not user_text:
        raise ValueError("review_chat requires non-empty text")
    run = hub.projection.snapshot.runs.get(run_id)
    if run is None:
        raise KeyError(f"unknown run_id: {run_id}")

    cur = run.side_review or SideReviewView(
        review_id=new_id("rev"),
        run_id=run_id,
        thread_id=run.thread_id,
        paused_at_turn=run.turn,
        status="active",
        model=hub._settings.active_model(),
    )
    requested_model = str(p.get("model") or cur.model or hub._settings.active_model()).strip()
    updated_msgs = [
        *cur.messages,
        SideReviewMessageView(role="user", text=user_text, created_at=utc_now_iso()),
    ]
    thinking_view = cur.model_copy(
        update={"status": "thinking", "model": requested_model, "messages": updated_msgs, "error": ""}
    )
    await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, thinking_view.model_dump(mode="json"))

    base = hub.observer_base_provider()
    if base is None:
        raise RuntimeError("No provider configured for side review chat")
    provider: Provider | None = base
    owns = False
    if not isinstance(base, ReplayProvider) and requested_model and requested_model != getattr(base, "model", ""):
        provider, owns = clone_observer_provider(base, requested_model)
    assert provider is not None

    try:
        seed = Message.user(_review_context_block(run), turn=0)
        conv = [
            seed,
            *[
                Message.user(m.text, turn=0) if m.role == "user" else Message.assistant(m.text, turn=0)
                for m in updated_msgs
            ],
        ]
        resp = await provider.complete(_SIDE_REVIEW_SYSTEM_PROMPT, conv, [])
        reply_text = resp.text.strip() or "(无回复)"
        done_view = thinking_view.model_copy(
            update={
                "status": "active",
                "model": str(getattr(provider, "model", "") or requested_model),
                "messages": [
                    *updated_msgs,
                    SideReviewMessageView(role="assistant", text=reply_text, created_at=utc_now_iso()),
                ],
                "error": "",
            }
        )
        await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, done_view.model_dump(mode="json"))
        return {"ok": True, "review_id": done_view.review_id}
    except Exception as exc:
        err_view = thinking_view.model_copy(update={"status": "active", "error": str(exc)})
        await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, err_view.model_dump(mode="json"))
        raise
    finally:
        if owns:
            with contextlib.suppress(Exception):
                await provider.close()


async def _distill_instruction(hub: ControlPlaneHub, review: SideReviewView) -> str:
    if not review.messages:
        return ""
    base = hub.observer_base_provider()
    if base is None or isinstance(base, ReplayProvider):
        last_user = next((m.text for m in reversed(review.messages) if m.role == "user"), "")
        return f"[用户旁路审查决策] {last_user}".strip()
    transcript = "\n".join(f"{'用户' if m.role == 'user' else '审查AI'}: {m.text}" for m in review.messages[-8:])
    resp = await base.complete(_DISTILL_SYSTEM_PROMPT, [Message.user(transcript, turn=0)], [])
    cleaned = resp.text.strip()
    return f"[用户旁路审查决策] {cleaned}" if cleaned else ""


async def _resolve_review(hub: ControlPlaneHub, p: dict[str, Any]) -> dict[str, Any]:
    run_id = str(p.get("run_id", ""))
    action = str(p.get("action", "")).strip()
    if action not in {"resume_keep", "resume_steer", "rewind_replan"}:
        raise ValueError(f"unsupported resolve_review action: {action!r}")

    run = hub.projection.snapshot.runs.get(run_id)
    if run is None:
        raise KeyError(f"unknown run_id: {run_id}")
    cur = run.side_review or SideReviewView(
        review_id=new_id("rev"), run_id=run_id, thread_id=run.thread_id, paused_at_turn=run.turn
    )

    if action == "resume_keep":
        resolved = cur.model_copy(update={"status": "resolved", "resolution": "keep", "error": ""})
        await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, resolved.model_dump(mode="json"))
        if run.status == "need_human":
            handle = hub.supervisor.get(run_id)
            if handle is None:
                await resume_run(hub, {"run_id": run_id}, allowed_statuses={"need_human"}, reset_guardrails=True)
                handle = hub._require_handle(run_id)
            handle.provide_human_input_and_resume("已通过旁路审查，确认继续执行当前方案。")
            return {"ok": True, "action": action, "run_id": run_id}
        return await resume_run(hub, {"run_id": run_id}, reset_guardrails=True)

    instruction = str(p.get("instruction") or "").strip()
    if not instruction:
        instruction = await _distill_instruction(hub, cur)
    if not instruction:
        raise ValueError("instruction is required when steering or replanning")

    if action == "resume_steer":
        resolved = cur.model_copy(
            update={"status": "resolved", "resolution": "steer", "draft_instruction": instruction, "error": ""}
        )
        await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, resolved.model_dump(mode="json"))
        if run.status == "need_human":
            handle = hub.supervisor.get(run_id)
            if handle is None:
                await resume_run(hub, {"run_id": run_id}, allowed_statuses={"need_human"}, reset_guardrails=True)
                handle = hub._require_handle(run_id)
            handle.provide_human_input_and_resume(instruction)
            return {"ok": True, "action": action, "run_id": run_id, "instruction": instruction}
        return await resume_run(hub, {"run_id": run_id, "prompt": instruction}, reset_guardrails=True)

    # action == "rewind_replan"
    at_turn_raw = p.get("at_turn")
    target_turn = int(at_turn_raw) if at_turn_raw is not None else max(0, run.turn - 1)
    target_turn = max(0, min(target_turn, run.turn))
    resolved = cur.model_copy(
        update={"status": "resolved", "resolution": "rewind", "draft_instruction": instruction, "error": ""}
    )
    await hub.emit_server_event(run_id, EventKind.SIDE_REVIEW_UPDATED, resolved.model_dump(mode="json"))
    forked = await fork_run(hub, {"run_id": run_id, "at_turn": target_turn})
    new_tid = str(forked["thread_id"])
    started = await hub.handle_command({
        "type": "cmd.run.start",
        "payload": {"thread_id": new_tid, "host_id": run.host_id, "prompt": instruction},
    })
    return {
        "ok": True,
        "action": action,
        "thread_id": new_tid,
        "run_id": started.get("run_id", ""),
        "instruction": instruction,
        "rewound_to_turn": target_turn,
    }


async def handle_observer_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.observer.refresh":
        return await hub.observer.trigger_manual_refresh(str(p.get("run_id", "")))
    if kind == "cmd.observer.pause_and_review":
        run = await _pause_run_for_review(hub, str(p.get("run_id", "")))
        return {"ok": True, "run_id": run.run_id, "status": run.status}
    if kind == "cmd.observer.review_chat":
        return await _run_review_chat(hub, p)
    if kind == "cmd.observer.resolve_review":
        return await _resolve_review(hub, p)
    raise ValueError(f"unsupported observer command: {kind}")


async def _bump_run_graph_version(hub: ControlPlaneHub, run_id: str) -> None:
    run = hub.projection.snapshot.runs.get(run_id)
    if run is None:
        return
    counts = await hub.memory_graph.summarize_counts(run_id=run_id)
    prev = run.observer or ObserverReportView(status="ready", turn=run.turn)
    updated = prev.model_copy(
        update={
            "node_count": counts["node_count"],
            "pitfall_count": counts["pitfall_count"],
            "deviation_count": counts["deviation_count"],
            "obstacle_count": counts["obstacle_count"],
            "graph_version": prev.graph_version + 1,
            "updated_at": utc_now_iso(),
        }
    )
    await hub.emit_server_event(run_id, EventKind.OBSERVER_UPDATED, updated.model_dump(mode="json"))


async def handle_memory_command(hub: ControlPlaneHub, kind: str, p: dict[str, Any]) -> dict[str, Any]:
    if kind == "cmd.memory.annotate":
        node_id = str(p.get("node_id", "")).strip()
        if not node_id:
            raise ValueError("node_id is required")
        updated = await hub.memory_graph.annotate_node(
            node_id,
            status=str(p["status"]).strip() if p.get("status") else None,
            confidence=str(p["confidence"]).strip() if p.get("confidence") else None,
            kind=str(p["kind"]).strip() if p.get("kind") else None,
            title=str(p["title"]) if "title" in p and p["title"] is not None else None,
            detail=str(p["detail"]) if "detail" in p and p["detail"] is not None else None,
        )
        run_id = str(p.get("run_id") or updated.run_id or "")
        if run_id:
            await _bump_run_graph_version(hub, run_id)
        return {"ok": True, "node": updated.to_dict()}

    if kind == "cmd.memory.add":
        run_id = str(p.get("run_id") or hub.projection.snapshot.active_run_id or "")
        run = hub.projection.snapshot.runs.get(run_id) if run_id else None
        host_id = str(p.get("host_id") or (run.host_id if run else hub.projection.snapshot.active_host_id) or "local")
        workspace = str(p.get("workspace") or (run.workspace if run else hub.hosts.get_config(host_id).workspace))
        scope = str(p.get("scope") or normalize_graph_scope(host_id, workspace))
        title = str(p.get("title", "")).strip()
        if not title:
            raise ValueError("title is required")
        nodes, _ = await hub.memory_graph.apply_patch(
            scope=scope,
            run_id=run_id,
            thread_id=run.thread_id if run else hub.projection.snapshot.active_thread_id,
            add_nodes=[{
                "kind": str(p.get("kind") or "pitfall"),
                "status": str(p.get("status") or "human_verified"),
                "confidence": "human_verified",
                "title": title,
                "detail": str(p.get("detail") or ""),
                "keywords": p.get("keywords") or [],
                "files": p.get("files") or [],
                "source_turns": [run.turn] if run and run.turn > 0 else [],
            }],
        )
        if run_id:
            await _bump_run_graph_version(hub, run_id)
        return {"ok": True, "node": nodes[0].to_dict() if nodes else None}

    if kind == "cmd.memory.delete":
        node_id = str(p.get("node_id", "")).strip()
        if not node_id:
            raise ValueError("node_id is required")
        deleted = await hub.memory_graph.delete_node(node_id)
        run_id = str(p.get("run_id") or hub.projection.snapshot.active_run_id or "")
        if run_id:
            await _bump_run_graph_version(hub, run_id)
        return {"ok": True, "deleted": deleted}

    raise ValueError(f"unsupported memory command: {kind}")
