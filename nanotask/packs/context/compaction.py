"""L2 Block Observation Clearing & L3 Phase-Aware / Active-Model Semantic Compaction."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from nanotask.core import CancellationToken, Message, Provider, ProviderError, TextPart
from nanotask.packs.context.mission import (
    MissionLedger,
    apply_mission_update,
    render_mission_summary,
)

DEFAULT_HANDOFF_SLOTS: tuple[str, ...] = (
    "原始目标 (Verbatim)",
    "已验证事实与锚点 (Pinned Evidence)",
    "已排除的死胡同 (Dead Ends)",
    "当前进度与下一步 (Active State)",
)


def clear_old_tool_observations(
    messages: list[Message],
    *,
    keep_recent_turns: int = 3,
    min_chars: int = 1_000,
    target_release_chars: int = 24_000,
) -> tuple[list[Message], int, int]:
    """L2: Clear whole older observations until the net character release target is met or candidates run out."""
    max_turn = max((m.turn for m in messages), default=0)
    cutoff = max_turn - keep_recent_turns
    released = 0
    cleared_count = 0
    out: list[Message] = []

    for msg in messages:
        if (
            msg.role == "tool"
            and not msg.pinned
            and msg.turn <= cutoff
            and not msg.metadata.get("observation_cleared")
            and released < target_release_chars
        ):
            text = msg.plain_text()
            if len(text) >= min_chars:
                stub = (
                    f"[Cleared observation: tool={msg.tool_name or 'tool'} "
                    f"turn={msg.turn} ({len(text)} chars); full record preserved in event log]"
                )
                released += max(0, len(text) - len(stub))
                cleared_count += 1
                out.append(
                    Message(
                        role="tool",
                        parts=(TextPart(stub),),
                        id=msg.id,
                        tool_call_id=msg.tool_call_id,
                        tool_name=msg.tool_name,
                        turn=msg.turn,
                        pinned=False,
                        metadata={**msg.metadata, "observation_cleared": True},
                    )
                )
                continue
        out.append(msg)
    return out, cleared_count, released


def archive_messages_to_disk(
    artifacts_dir: Path | None,
    run_id: str,
    turn: int,
    messages: Sequence[Message],
) -> Path | None:
    """Persist folded raw transcript chunks to disk so `search_run_archive` can recall any exact detail."""
    if artifacts_dir is None or not messages:
        return None
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    archive_path = artifacts_dir / f"{run_id}_archive.jsonl"
    with archive_path.open("a", encoding="utf-8") as fh:
        for msg in messages:
            rec = {
                "archived_at_turn": turn,
                "turn": msg.turn,
                "role": msg.role,
                "tool_name": msg.tool_name,
                "is_error": bool(msg.metadata.get("is_error")),
                "text": msg.plain_text()[:8000],
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return archive_path


def search_archived_messages(
    artifacts_dir: Path | None,
    run_id: str,
    query: str,
    *,
    max_hits: int = 12,
) -> list[dict[str, Any]]:
    """Keyword search across archived earlier-phase transcripts for a run."""
    if artifacts_dir is None or not query.strip():
        return []
    archive_path = artifacts_dir / f"{run_id}_archive.jsonl"
    if not archive_path.is_file():
        return []
    needle = query.strip().casefold()
    hits: list[dict[str, Any]] = []
    for raw in archive_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw.strip():
            continue
        try:
            rec = json.loads(raw)
        except ValueError:
            continue
        text = str(rec.get("text") or "")
        if needle in text.casefold() or needle in str(rec.get("tool_name") or "").casefold():
            hits.append({
                "turn": rec.get("turn"),
                "role": rec.get("role"),
                "tool_name": rec.get("tool_name"),
                "snippet": text[:500],
            })
            if len(hits) >= max_hits:
                break
    return hits


def build_structured_handoff(
    messages: Sequence[Message],
    *,
    pinned_facts: Sequence[str] = (),
    extra_slots: Sequence[str] = (),
    custom_summary: str = "",
    tail_turns: int = 3,
    mission: MissionLedger | None = None,
    artifacts_dir: Path | None = None,
    run_id: str = "",
    current_turn: int = 0,
) -> list[Message]:
    """L3: Fold old transcript into a structured anti-amnesia handoff while keeping verbatim tail, pins & Mission Ledger."""
    if not messages:
        return []
    max_turn = max(m.turn for m in messages)
    tail_cutoff = max(0, max_turn - max(1, tail_turns) + 1)
    # Normally a tool batch shares one turn. If a batch straddles the cutoff,
    # retain the entire batch rather than emitting an output without its call.
    call_turns = {call.id: m.turn for m in messages for call in m.tool_calls}
    for m in reversed(messages):
        if m.turn >= tail_cutoff and m.tool_call_id in call_turns:
            tail_cutoff = min(tail_cutoff, call_turns[m.tool_call_id])

    older_msgs = [m for m in messages if not m.pinned and m.turn < tail_cutoff]

    if not older_msgs and not custom_summary:
        return list(messages)

    if run_id and older_msgs:
        archive_messages_to_disk(artifacts_dir, run_id, current_turn or max_turn, older_msgs)

    users = [m for m in messages if m.role == "user"]
    pinned_users = [m for m in users if m.pinned]
    goal = pinned_users[-1] if pinned_users else next(iter(users), None)
    goal_parts = goal.parts if goal is not None else ()
    if goal is not None and "goal_part_count" in goal.metadata:
        # Refolding reuses the verbatim goal, not the previous handoff around it.
        goal_parts = goal_parts[1:1 + int(goal.metadata["goal_part_count"])]
    pinned_msgs = [m for m in messages if m.pinned and m.turn < tail_cutoff and m is not goal]
    tail_msgs = [m for m in messages if m.turn >= tail_cutoff and m is not goal]

    dead_ends: list[str] = list(mission.dead_ends) if mission else []
    recent_actions: list[str] = []
    for msg in older_msgs:
        if msg.role == "tool" and msg.metadata.get("is_error"):
            line = f"Turn {msg.turn} ({msg.tool_name}): {msg.plain_text()[:160]}"
            if line not in dead_ends:
                dead_ends.append(line)
        elif msg.role == "assistant" and msg.tool_calls:
            names = ", ".join(c.name for c in msg.tool_calls)
            recent_actions.append(f"- Turn {msg.turn}: called {names}")

    sections: list[str] = []
    if mission is not None and not mission.is_empty():
        sections.append(render_mission_summary(mission))
    sections.extend([
        f"## {DEFAULT_HANDOFF_SLOTS[1]}\n"
        + ("\n".join(f"- {f}" for f in pinned_facts) if pinned_facts else "- (none pinned yet)"),
        f"## {DEFAULT_HANDOFF_SLOTS[2]}\n"
        + ("\n".join(f"- {d}" for d in dead_ends[-10:]) if dead_ends else "- (none recorded)"),
        f"## {DEFAULT_HANDOFF_SLOTS[3]}\n"
        + (custom_summary if custom_summary else ("\n".join(recent_actions[-10:]) or "- Continuing task")),
    ])
    for slot in extra_slots:
        sections.append(f"## {slot}\n- (preserve verified domain facts via mission_update)")

    header = "[Structured Context Handoff — folded raw turns archived; use search_run_archive to recall exact logs]"
    handoff_msg = Message(
        role="user",
        parts=(TextPart(f"{header}\n\n## {DEFAULT_HANDOFF_SLOTS[0]}"),
               *goal_parts, TextPart("\n\n".join(sections))),
        turn=tail_cutoff,
        pinned=True,
        metadata={"structured_handoff": True, "folded_messages": len(older_msgs),
                  "goal_part_count": len(goal_parts)},
    )
    folded = [handoff_msg]
    for msg in (*pinned_msgs, *tail_msgs):
        previous = folded[-1]
        if previous.role == msg.role == "user":
            folded[-1] = replace(previous, parts=(*previous.parts, *msg.parts),
                                 pinned=previous.pinned or msg.pinned)
        else:
            folded.append(replace(msg, turn=max(previous.turn, msg.turn)))
    return folded


async def semantic_compact_with_provider(
    provider: Provider,
    messages: Sequence[Message],
    *,
    mission: MissionLedger,
    pinned_facts: Sequence[str] = (),
    extra_slots: Sequence[str] = (),
    tail_turns: int = 3,
    artifacts_dir: Path | None = None,
    run_id: str = "",
    current_turn: int = 0,
    cancel: CancellationToken | None = None,
) -> tuple[list[Message], dict[str, Any]]:
    """Use the active main model to semantically extract discoveries/dead-ends/WIP before folding old turns."""
    if cancel is not None:
        cancel.raise_if_cancelled()
    if not messages:
        return [], {"status": "skipped"}
    max_turn = max(m.turn for m in messages)
    tail_cutoff = max(0, max_turn - tail_turns + 1)
    older_msgs = [m for m in messages if not m.pinned and m.turn < tail_cutoff]
    if len(older_msgs) < 4:
        return (
            build_structured_handoff(
                messages,
                pinned_facts=pinned_facts,
                extra_slots=extra_slots,
                tail_turns=tail_turns,
                mission=mission,
                artifacts_dir=artifacts_dir,
                run_id=run_id,
                current_turn=current_turn,
            ),
            {"status": "skipped"},
        )

    excerpt_lines: list[str] = []
    budget = 28_000
    for msg in older_msgs:
        snippet = msg.plain_text()[:1200]
        header = f"[turn={msg.turn} role={msg.role}" + (f" tool={msg.tool_name}" if msg.tool_name else "") + "]"
        block = f"{header}\n{snippet}"
        if budget - len(block) < 0:
            break
        excerpt_lines.append(block)
        budget -= len(block)

    compaction_prompt = (
        "You are performing lossless technical context compaction for an ongoing long-horizon task.\n"
        "Preserve exact file paths, function/symbol names, hex offsets, error codes, verified conclusions, and ruled-out dead ends.\n"
        "Return ONLY valid JSON with keys:\n"
        '{"new_discoveries": [{"fact": "...", "evidence": "...", "status": "verified"}], '
        '"new_dead_ends": ["..."], "open_questions": ["..."], "wip_summary": "concise current-phase handoff"}'
    )
    user_payload = (
        f"Current Mission Ledger:\n{render_mission_summary(mission) or '(empty)'}\n\n"
        f"Transcript Segment to Fold:\n" + "\n\n".join(excerpt_lines)
    )

    wip_summary = ""
    diagnostic: dict[str, Any] = {"status": "applied"}
    try:
        resp = await provider.complete(
            compaction_prompt,
            [Message.user(user_payload, turn=0)],
            [],
            cancel=cancel,
        )
    except ProviderError as exc:
        if cancel is not None:
            cancel.raise_if_cancelled()
        diagnostic = {"status": "failed", "kind": type(exc).__name__, "status_code": exc.status_code}
    else:
        if cancel is not None:
            cancel.raise_if_cancelled()
        parsed = _extract_json_object(resp.text)
        if parsed is None:
            diagnostic = {"status": "failed", "kind": "invalid_json", "message": "Expected a JSON object"}
        else:
            apply_mission_update(
                mission,
                add_discoveries=parsed.get("new_discoveries"),
                add_dead_ends=parsed.get("new_dead_ends"),
                open_questions=parsed.get("open_questions") if "open_questions" in parsed else None,
            )
            wip_summary = str(parsed.get("wip_summary") or "").strip()

    folded = build_structured_handoff(
        messages,
        pinned_facts=pinned_facts,
        extra_slots=extra_slots,
        custom_summary=wip_summary,
        tail_turns=tail_turns,
        mission=mission,
        artifacts_dir=artifacts_dir,
        run_id=run_id,
        current_turn=current_turn,
    )
    return folded, diagnostic


def _extract_json_object(text: str) -> dict[str, Any] | None:
    s = text.strip()
    if "```" in s:
        parts = s.split("```")
        for chunk in parts:
            cleaned = chunk.removeprefix("json").strip()
            if cleaned.startswith("{") and cleaned.endswith("}"):
                s = cleaned
                break
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        loaded = json.loads(s[start : end + 1])
        return loaded if isinstance(loaded, dict) else None
    except json.JSONDecodeError:
        return None
