"""Pure helper functions for AcpRunDriver prompt building, usage mapping, and Mission steps."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from nanotask.acp import AcpClient, AcpConfigOption, PermissionOption
from nanotask.core import ImagePart, RunState, TextPart, TokenUsage
from nanotask.providers import encode_image_part


@dataclass(slots=True)
class ApprovalDecision:
    approve: bool
    call_id: str
    reason: str = ""


@dataclass(slots=True)
class ActiveTurnState:
    text_chunks: list[str]
    thought_chunks: list[str]
    started_tools: set[str]
    completed_tools: set[str]
    tool_names: dict[str, str]
    tool_args: dict[str, dict[str, Any]] = field(default_factory=dict)
    tool_started_at: dict[str, float] = field(default_factory=dict)
    active_session_id: str = ""
    last_mission_sig: tuple[tuple[str, str], ...] = ()


async def apply_session_options(
    client: AcpClient,
    session_id: str,
    config_options: Any,
    *,
    model: str,
    effort: str,
) -> None:
    if model:
        await client.set_model(session_id, model)
    if not effort:
        return
    for opt in config_options:
        if not isinstance(opt, AcpConfigOption):
            continue
        if opt.category in {"thought_level", "reasoning_effort"} or opt.id in {
            "effort",
            "reasoning_effort",
            "thinking_level",
        }:
            if any(val.value == effort for val in opt.options):
                await client.set_config_option(session_id, opt.id, effort)
            break


def extract_latest_user(state: RunState) -> tuple[str, str, list[Any]]:
    user_msgs = [m for m in state.messages if m.role == "user"]
    latest = user_msgs[-1] if user_msgs else None
    if latest is None:
        return "", "", []
    prompt_text = latest.plain_text()
    display_prompt = str(latest.metadata.get("display_prompt") or prompt_text)
    raw_att = latest.metadata.get("attachments")
    attachments = list(raw_att) if isinstance(raw_att, list) else []
    return prompt_text, display_prompt, attachments


def build_prompt_blocks(
    state: RunState,
    *,
    prompt_text: str,
    system_prompt: str,
    supports_image: bool,
) -> list[dict[str, Any]]:
    sections: list[str] = []
    if system_prompt.strip():
        sections.append(f"[System Instructions]\n{system_prompt.strip()}")
    prior = [
        f"{m.role.upper()}: {m.plain_text()}"
        for m in state.messages[:-1]
        if m.plain_text().strip()
    ]
    if prior and system_prompt.strip():
        sections.append("[Prior Thread Context]\n" + "\n\n".join(prior[-12:]))
    if prompt_text.strip():
        sections.append(prompt_text.strip())
    blocks: list[dict[str, Any]] = []
    if sections:
        blocks.append({"type": "text", "text": "\n\n".join(sections)})

    latest_user = next((m for m in reversed(state.messages) if m.role == "user"), None)
    if latest_user is not None:
        for part in latest_user.parts:
            if isinstance(part, ImagePart) and supports_image:
                mime, data_b64 = encode_image_part(part)
                blocks.append({"type": "image", "mimeType": mime, "data": data_b64})
            elif isinstance(part, TextPart) and not sections:
                blocks.append({"type": "text", "text": part.text})
    return blocks or [{"type": "text", "text": "Continue."}]


def extract_chunk_text(update: Mapping[str, Any]) -> str:
    content = update.get("content")
    if isinstance(content, Mapping) and content.get("type") == "text":
        val = content.get("text")
        return str(val) if isinstance(val, str) else ""
    return ""


def usage_from_acp(report: Any) -> TokenUsage:
    if report is None:
        return TokenUsage()
    return TokenUsage(
        input_tokens=int(report.input_tokens),
        output_tokens=int(report.output_tokens),
        cached_tokens=int(report.cached_read_tokens),
        reasoning_tokens=int(report.thought_tokens),
    )


def select_permission_outcome(
    options: tuple[PermissionOption, ...], *, allow: bool
) -> dict[str, Any]:
    preferred = ("allow_once", "allow_always") if allow else ("reject_once", "reject_always")
    for kind in preferred:
        for opt in options:
            if opt.kind == kind:
                return {"outcome": {"outcome": "selected", "optionId": opt.option_id}}
    if allow and options:
        return {"outcome": {"outcome": "selected", "optionId": options[0].option_id}}
    return {"outcome": {"outcome": "cancelled"}}


def build_mission_from_steps(
    state: RunState,
    raw_steps: Any,
    last_sig: tuple[tuple[str, str], ...],
) -> tuple[tuple[tuple[str, str], ...], dict[str, Any] | None]:
    if not isinstance(raw_steps, list):
        return last_sig, None
    status_map = {
        "done": "completed",
        "completed": "completed",
        "in_progress": "in_progress",
        "running": "in_progress",
        "active": "in_progress",
        "skipped": "skipped",
        "cancelled": "skipped",
    }
    phases: list[dict[str, str]] = []
    sig_items: list[tuple[str, str]] = []
    for idx, item in enumerate(raw_steps, start=1):
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        raw_st = str(item.get("status") or "pending").strip().casefold()
        phase_status = status_map[raw_st] if raw_st in status_map else "planned"
        phases.append({
            "id": f"step_{idx}",
            "title": title,
            "status": phase_status,
            "objective": "",
            "outcome": "",
        })
        sig_items.append((title, phase_status))
    sig = tuple(sig_items)
    if not phases or sig == last_sig:
        return last_sig, None
    _, disp, _ = extract_latest_user(state)
    goal = disp.strip().splitlines()[0][:120] if disp.strip() else "Mission Plan"
    return sig, {
        "goal": goal,
        "phases": phases,
        "discoveries": [],
        "dead_ends": [],
        "open_questions": [],
        "replan_log": [],
    }
