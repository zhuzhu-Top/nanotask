"""Thread history extraction and fork-context assembly helpers for ControlPlaneHub."""

from __future__ import annotations

from typing import Any

from nanotask.core import Message
from nanotask.server.protocol import MissionView, RunView, UIStateSnapshot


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
    if run.status != "completed" or not run.final_text:
        return []
    history = [Message.user(run.user_prompt, turn=0)] if run.user_prompt else []
    return [*history, Message.assistant(run.final_text, turn=0)]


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
