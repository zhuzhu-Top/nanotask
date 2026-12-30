"""AcpRunDriver: peer RunExecutor running tasks via an ACP agent process and projecting RunEvents."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from nanotask.acp import (
    AcpClient,
    AcpConfigOption,
    AcpError,
    AcpSessionPool,
    ElicitationRequestParams,
    McpServerStdio,
    PermissionOption,
    PermissionRequestParams,
    SessionHandlers,
)
from nanotask.core import (
    ApprovalRequest,
    CancellationToken,
    Checkpoint,
    EventBus,
    EventKind,
    ImagePart,
    Message,
    RunCancelledError,
    RunEvent,
    RunOutcome,
    RunResult,
    RunState,
    RunStatus,
    Store,
    TextPart,
    TokenUsage,
    ToolCall,
    new_id,
)
from nanotask.core.checkpoint import snapshot_run
from nanotask.providers import encode_image_part

PermissionMode = Literal["ask", "auto_read", "skip_all"]


@dataclass(slots=True)
class _ApprovalDecision:
    approve: bool
    call_id: str
    reason: str = ""


@dataclass(slots=True)
class _ActiveTurnState:
    text_chunks: list[str]
    thought_chunks: list[str]
    started_tools: set[str]
    completed_tools: set[str]
    tool_names: dict[str, str]
    tool_args: dict[str, dict[str, Any]] = field(default_factory=dict)
    tool_started_at: dict[str, float] = field(default_factory=dict)
    active_session_id: str = ""
    last_mission_sig: tuple[tuple[str, str], ...] = ()


class AcpRunDriver:
    """Executes NanoTask runs through an ACP subprocess while preserving RunEvent/UIProjection parity."""

    def __init__(
        self,
        *,
        pool: AcpSessionPool,
        store: Store,
        event_bus: EventBus,
        profile_id: str,
        workspace: str,
        command: str = "",
        extra_args: Sequence[str] = (),
        env: Mapping[str, str] | None = None,
        model: str = "",
        effort: str = "",
        auto_compact_override: str = "",
        init_timeout: float | None = None,
        mcp_servers: Sequence[McpServerStdio] = (),
        permission_mode: PermissionMode = "skip_all",
        ask_tools: Sequence[str] = (),
        deny_tools: Sequence[str] = (),
        advertised_tools: Sequence[str] = (),
        context_window_tokens: int = 128_000,
        system_prompt: str = "",
        owns_pool: bool = False,
    ) -> None:
        self.pool = pool
        self.store = store
        self.event_bus = event_bus
        self.profile_id = profile_id
        self.workspace = workspace
        self.command = command
        self.extra_args = tuple(extra_args)
        self.env = dict(env or {})
        self.model = model.strip()
        self.effort = effort.strip()
        self.auto_compact_override = auto_compact_override.strip()
        self.init_timeout = init_timeout
        self.mcp_servers = tuple(mcp_servers)
        self.permission_mode = permission_mode
        self.ask_tools = set(ask_tools)
        self.deny_tools = set(deny_tools)
        self.advertised_tools = tuple(advertised_tools)
        self.context_window_tokens = context_window_tokens
        self.system_prompt = system_prompt
        self._owns_pool = owns_pool

        self._active_clients: dict[str, tuple[AcpClient, str]] = {}
        self._pending_approvals: dict[str, asyncio.Future[_ApprovalDecision]] = {}
        self._pending_humans: dict[str, asyncio.Future[str]] = {}
        self._interaction_locks: dict[str, asyncio.Lock] = {}
        self._turn_states: dict[str, _ActiveTurnState] = {}

    async def run(
        self,
        state: RunState,
        *,
        cancel: CancellationToken | None = None,
        approved_call_ids: set[str] | None = None,
    ) -> RunResult:
        token = cancel or CancellationToken()
        prompt_text, display_prompt, attachments = _extract_latest_user(state)
        if state.pending_approval is not None:
            approved = approved_call_ids == {state.pending_approval.tool_call.id}
            call_name = state.pending_approval.tool_call.name
            state.pending_approval = None
            state.pending_tool_calls = []
            note = (
                f"User approved tool call '{call_name}'; please proceed."
                if approved
                else f"User rejected tool call '{call_name}'; proceed without it."
            )
            prompt_text = f"{note}\n{prompt_text}".strip()

        state.status = RunStatus.RUNNING
        state.outcome = None
        state.final_text = ""
        state.error = None
        await self.store.save_run_summary(state)
        await self._emit(
            state,
            EventKind.RUN_STARTED,
            {
                "turn": state.turn,
                "resume_gen": state.resume_generation,
                "thread_id": state.thread_id,
                "model": self.model or self.profile_id,
                "system_prompt": self.system_prompt,
                "tools": list(self.advertised_tools),
                "prompt": display_prompt,
            },
        )
        if (display_prompt or attachments) and state.turn == state.resume_generation == 0:
            await self._emit(
                state,
                EventKind.USER_MESSAGE,
                {"turn": 0, "text": display_prompt, "attachments": attachments},
            )

        client: AcpClient | None = None
        session_id = ""
        try:
            client = await self.pool.acquire(
                profile_id=self.profile_id,
                command=self.command,
                extra_args=self.extra_args,
                cwd=Path(self.workspace),
                env=self.env,
                auto_compact_override=self.auto_compact_override,
                init_timeout=self.init_timeout,
            )
            session_id, is_fresh = await self._open_or_load_session(client, state)
            self._active_clients[state.run_id] = (client, session_id)

            state.turn += 1
            await self._emit(state, EventKind.TURN_STARTED, {"turn": state.turn})
            await self._emit(
                state,
                EventKind.CONTEXT_BUILT,
                {
                    "turn": state.turn,
                    "context_window_tokens": self.context_window_tokens,
                    "acp_profile": self.profile_id,
                    "acp_session_id": session_id,
                },
            )
            await self._save_checkpoint(state)

            turn_ctx = _ActiveTurnState(
                text_chunks=[],
                thought_chunks=[],
                started_tools=set(),
                completed_tools=set(),
                tool_names={},
                active_session_id=session_id,
            )
            self._turn_states[state.run_id] = turn_ctx
            client.bind_session(
                session_id,
                SessionHandlers(
                    on_update=lambda u: self._on_session_update(state, client, turn_ctx, u),
                    on_permission=lambda req: self._on_permission(state, client, req),
                    on_elicitation=lambda ereq: self._on_elicitation(state, ereq),
                ),
            )

            blocks = _build_prompt_blocks(
                state,
                prompt_text=prompt_text,
                system_prompt=self.system_prompt if is_fresh else "",
                supports_image=bool(
                    client.initialized
                    and client.initialized.agent_capabilities.prompt_capabilities.image
                ),
            )
            prompt_res = await self._run_prompt_with_cancel(client, session_id, blocks, token)
            final_text = "".join(turn_ctx.text_chunks)
            usage = _usage_from_acp(prompt_res.usage)
            state.usage = state.usage.add(usage)
            if usage.input_tokens:
                state.last_input_tokens = usage.input_tokens
            if usage.cached_tokens:
                state.last_cached_tokens = usage.cached_tokens
            state.messages.append(
                Message.assistant(
                    final_text,
                    turn=state.turn,
                    metadata={"reasoning_summary": "".join(turn_ctx.thought_chunks)},
                )
            )
            await self._emit(
                state,
                EventKind.MODEL_COMPLETED,
                {
                    "turn": state.turn,
                    "finish_reason": prompt_res.stop_reason,
                    "text": final_text,
                    "reasoning_summary": "".join(turn_ctx.thought_chunks),
                    "tool_calls": [],
                    "usage": {
                        "input": usage.input_tokens,
                        "output": usage.output_tokens,
                        "cached": usage.cached_tokens,
                        "cumulative": True,
                        "disjoint_cache": client.dialect.dialect_id == "antigravity",
                    },
                },
            )
            state.finish(RunOutcome.SUCCESS, final_text)
            await self._save_checkpoint(state)
        except RunCancelledError as exc:
            state.finish(RunOutcome.CANCELLED, error=exc.reason)
        except asyncio.CancelledError:
            token.cancel("run task interrupted")
            state.finish(RunOutcome.INTERRUPTED, error=token.reason)
            raise
        except AcpError as exc:
            if client is not None:
                classified = client.dialect.classify_error(exc)
                msg = classified.message
                if classified.replaces_session:
                    state.pack_data.pop("acp", None)
                if not client.is_alive:
                    await self.pool.evict(client)
            else:
                msg = str(exc)
            state.finish(RunOutcome.FAILURE, error=msg)
            await self._emit(state, EventKind.ERROR_RAISED, {"kind": "acp", "message": msg})
            raise AcpError(msg, code=exc.code, data=exc.data, retryable=exc.retryable) from exc
        except Exception as exc:
            state.finish(RunOutcome.FAILURE, error=str(exc))
            await self._emit(
                state,
                EventKind.ERROR_RAISED,
                {"kind": type(exc).__name__, "message": str(exc)},
            )
            raise
        finally:
            if client is not None and session_id:
                client.unbind_session(session_id)
            self._active_clients.pop(state.run_id, None)
            self._turn_states.pop(state.run_id, None)
            self._cancel_pending_futures(state.run_id)
            self._interaction_locks.pop(state.run_id, None)
            await self.store.save_run_summary(state)
            if state.is_terminal:
                await self._emit(
                    state,
                    EventKind.RUN_FINISHED,
                    {
                        "status": state.status.value,
                        "outcome": state.outcome.value if state.outcome else None,
                        "error": state.error,
                    },
                )
        return self.result_for_state(state)

    async def steer(self, state: RunState, text: str) -> bool:
        cleaned = text.strip()
        if not cleaned:
            return False
        active = self._active_clients.get(state.run_id)
        if active is None:
            return False
        client, sid = active
        await self._emit(state, EventKind.STEER_RECEIVED, {"turn": state.turn, "text": cleaned})
        await client.prompt(sid, [{"type": "text", "text": cleaned}])
        return True

    def resolve_approval(
        self,
        run_id: str,
        *,
        approve: bool,
        call_id: str | None = None,
        reason: str = "",
    ) -> bool:
        fut = self._pending_approvals.get(run_id)
        if fut is None or fut.done():
            return False
        fut.set_result(_ApprovalDecision(approve=approve, call_id=call_id or "", reason=reason))
        return True

    def resolve_human_input(self, run_id: str, text: str) -> bool:
        fut = self._pending_humans.get(run_id)
        if fut is None or fut.done():
            return False
        fut.set_result(text)
        return True

    def result_for_state(self, state: RunState) -> RunResult:
        return RunResult(
            run_id=state.run_id,
            status=state.status,
            outcome=state.outcome,
            final_text=state.final_text,
            error=state.error,
            turns=state.turn,
            usage=state.usage,
            artifacts=tuple(state.artifacts),
            pending_approval=state.pending_approval,
        )

    async def close(self) -> None:
        if self._owns_pool:
            await self.pool.close_all()

    async def _open_or_load_session(
        self, client: AcpClient, state: RunState
    ) -> tuple[str, bool]:
        acp_meta = state.pack_data.get("acp")
        existing_id = str(acp_meta.get("session_id", "")) if isinstance(acp_meta, dict) else ""
        thread_resume = bool(acp_meta.get("thread_resume")) if isinstance(acp_meta, dict) else False
        if existing_id and (state.turn > 0 or state.resume_generation > 0 or thread_resume):
            loaded = await client.load_session(
                existing_id,
                self.workspace,
                mcp_servers=self.mcp_servers,
            )
            await self._apply_session_options(client, loaded.session_id, loaded.config_options)
            return loaded.session_id, False

        created = await client.new_session(self.workspace, mcp_servers=self.mcp_servers)
        state.pack_data["acp"] = {"session_id": created.session_id, "profile": self.profile_id}
        await self._apply_session_options(client, created.session_id, created.config_options)
        return created.session_id, True

    async def _apply_session_options(
        self,
        client: AcpClient,
        session_id: str,
        config_options: Sequence[AcpConfigOption],
    ) -> None:
        if self.model:
            await client.set_model(session_id, self.model)
        if not self.effort:
            return
        for opt in config_options:
            if opt.category in {"thought_level", "reasoning_effort"} or opt.id in {
                "effort",
                "reasoning_effort",
                "thinking_level",
            }:
                if any(val.value == self.effort for val in opt.options):
                    await client.set_config_option(session_id, opt.id, self.effort)
                break

    async def _run_prompt_with_cancel(
        self,
        client: AcpClient,
        session_id: str,
        blocks: list[dict[str, Any]],
        cancel: CancellationToken,
    ) -> Any:
        prompt_task = asyncio.create_task(client.prompt(session_id, blocks))
        cancel_task = asyncio.create_task(cancel.wait())
        try:
            done, _ = await asyncio.wait(
                {prompt_task, cancel_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if cancel_task in done:
                await client.cancel(session_id)
                with contextlib.suppress(TimeoutError, Exception):
                    await asyncio.wait_for(prompt_task, timeout=2.0)
                raise RunCancelledError(cancel_task.result())
            return prompt_task.result()
        finally:
            if not cancel_task.done():
                cancel_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_task
            if not prompt_task.done():
                prompt_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await prompt_task

    async def _on_session_update(
        self,
        state: RunState,
        client: AcpClient,
        turn_ctx: _ActiveTurnState,
        update: dict[str, Any],
    ) -> None:
        kind = str(update.get("sessionUpdate") or "")
        if kind == "agent_message_chunk":
            text = _extract_chunk_text(update)
            if text:
                notice = client.dialect.classify_notice(text)
                if notice is not None:
                    await self._emit(
                        state,
                        EventKind.ERROR_RAISED,
                        {"kind": notice.category, "message": notice.message},
                    )
                turn_ctx.text_chunks.append(text)
                await self._emit(state, EventKind.MODEL_DELTA, {"turn": state.turn, "text": text})
            return

        if kind == "agent_thought_chunk":
            text = _extract_chunk_text(update)
            if text:
                turn_ctx.thought_chunks.append(text)
                await self._emit(state, EventKind.MODEL_DELTA, {"turn": state.turn, "thought": text})
            return

        if kind in {"tool_call", "tool_call_update"}:
            norm = client.dialect.normalize_tool_update(update)
            if not norm.call_id:
                return
            if norm.call_id not in turn_ctx.started_tools:
                turn_ctx.started_tools.add(norm.call_id)
                turn_ctx.tool_names[norm.call_id] = norm.name
                turn_ctx.tool_args[norm.call_id] = dict(norm.arguments)
                turn_ctx.tool_started_at[norm.call_id] = time.monotonic()
                await self._emit(
                    state,
                    EventKind.TOOL_STARTED,
                    {
                        "turn": state.turn,
                        "call_id": norm.call_id,
                        "tool": norm.name,
                        "arguments": norm.arguments,
                    },
                )
            else:
                turn_ctx.tool_args[norm.call_id] = {
                    **turn_ctx.tool_args.get(norm.call_id, {}),
                    **norm.arguments,
                }
            if norm.name in {"Run update_steps", "update_steps"}:
                await self._maybe_emit_mission_from_steps(state, turn_ctx, norm.arguments.get("steps"))
            if norm.status in {"completed", "failed", "error"} and norm.call_id not in turn_ctx.completed_tools:
                turn_ctx.completed_tools.add(norm.call_id)
                merged_args = turn_ctx.tool_args.get(norm.call_id, norm.arguments)
                started_ts = turn_ctx.tool_started_at.get(norm.call_id)
                duration_ms = int((time.monotonic() - started_ts) * 1000) if started_ts is not None else 0
                tool_name = norm.name if norm.name in {"edit", "write", "read", "exec", "view_image"} else turn_ctx.tool_names.get(norm.call_id, norm.name)
                await self._emit(
                    state,
                    EventKind.TOOL_COMPLETED,
                    {
                        "turn": state.turn,
                        "call_id": norm.call_id,
                        "tool": tool_name,
                        "arguments": merged_args,
                        "preview": norm.output[:500],
                        "output": norm.output,
                        "is_error": norm.is_error,
                        "duration_ms": duration_ms,
                    },
                )
                if turn_ctx.started_tools == turn_ctx.completed_tools and not state.is_terminal:
                    await self._save_checkpoint(state)
            return

        if kind == "usage_update":
            size = update.get("size")
            used = update.get("used")
            if isinstance(size, int) and size > 0:
                resolved = client.dialect.resolve_context_window(
                    size,
                    model_id=self.model,
                    env=client.effective_env,
                )
                self.context_window_tokens = resolved
                await self._emit(
                    state,
                    EventKind.CONTEXT_BUILT,
                    {
                        "turn": state.turn,
                        "context_window_tokens": resolved,
                        "estimated_tokens": used if isinstance(used, int) else 0,
                    },
                )

    async def _maybe_emit_mission_from_steps(
        self,
        state: RunState,
        turn_ctx: _ActiveTurnState,
        raw_steps: Any,
    ) -> None:
        if not isinstance(raw_steps, list):
            return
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
        if not phases or sig == turn_ctx.last_mission_sig:
            return
        turn_ctx.last_mission_sig = sig
        _, disp, _ = _extract_latest_user(state)
        goal = disp.strip().splitlines()[0][:120] if disp.strip() else "Mission Plan"
        await self._emit(
            state,
            EventKind.ARTIFACT_CREATED,
            {
                "artifact_id": new_id("art"),
                "kind": "mission",
                "title": "Mission Plan",
                "path": "",
                "data": {
                    "goal": goal,
                    "phases": phases,
                    "discoveries": [],
                    "dead_ends": [],
                    "open_questions": [],
                    "replan_log": [],
                },
            },
        )

    async def _on_permission(
        self,
        state: RunState,
        client: AcpClient,
        req: PermissionRequestParams,
    ) -> dict[str, Any]:
        norm = client.dialect.normalize_tool_update(req.tool_call)
        tool_name = norm.name or "tool"
        call_id = norm.call_id or new_id("call")
        options = tuple(req.options)

        if tool_name in self.deny_tools:
            return _select_permission_outcome(options, allow=False)
        if self.permission_mode == "skip_all":
            return _select_permission_outcome(options, allow=True)
        if (
            self.permission_mode == "auto_read"
            and norm.kind in {"read", "search"}
            and tool_name not in self.ask_tools
        ):
            return _select_permission_outcome(options, allow=True)

        warning = client.dialect.extract_permission_warning(options)
        cmd_arg = norm.arguments.get("command")
        path_arg = norm.arguments.get("path") or norm.arguments.get("file_path")
        detail = ""
        if isinstance(cmd_arg, str) and cmd_arg.strip():
            detail = cmd_arg.strip()
        elif isinstance(path_arg, str) and path_arg.strip():
            detail = path_arg.strip()
        if len(detail) > 160:
            detail = detail[:157] + "..."
        if warning and detail and detail not in warning:
            reason = f"{warning} — {detail}"
        elif warning:
            reason = warning
        elif detail:
            reason = f"{tool_name}: {detail}"
        else:
            reason = f"ACP agent requested permission for {tool_name}"
        approval = ApprovalRequest(
            id=new_id("apr"),
            run_id=state.run_id,
            tool_call=ToolCall(id=call_id, name=tool_name, arguments=norm.arguments),
            reason=reason,
            risk="high" if warning else "medium",
            hook_name="acp",
        )

        lock = self._interaction_locks.setdefault(state.run_id, asyncio.Lock())
        async with lock:
            state.status = RunStatus.WAITING_APPROVAL
            state.pending_approval = approval
            state.pending_tool_calls = [approval.tool_call]
            await self._emit(
                state,
                EventKind.APPROVAL_REQUESTED,
                {
                    "approval_id": approval.id,
                    "call_id": call_id,
                    "tool": tool_name,
                    "reason": reason,
                    "risk": approval.risk,
                },
            )
            await self._save_checkpoint(state)

            loop = asyncio.get_running_loop()
            fut: asyncio.Future[_ApprovalDecision] = loop.create_future()
            self._pending_approvals[state.run_id] = fut
            try:
                decision = await fut
            finally:
                self._pending_approvals.pop(state.run_id, None)
                state.pending_approval = None
                state.pending_tool_calls = []
                if not state.is_terminal:
                    state.status = RunStatus.RUNNING
                    await self.store.save_run_summary(state)

            await self._emit(
                state,
                EventKind.APPROVAL_RESOLVED,
                {
                    "approval_id": approval.id,
                    "call_id": call_id,
                    "tool": tool_name,
                    "approved": decision.approve,
                },
            )
            if not state.is_terminal:
                await self._save_checkpoint(state)
            return _select_permission_outcome(options, allow=decision.approve)

    async def _on_elicitation(
        self, state: RunState, ereq: ElicitationRequestParams
    ) -> dict[str, Any]:
        reason = ereq.message.strip() or "ACP agent requested user input"
        lock = self._interaction_locks.setdefault(state.run_id, asyncio.Lock())
        async with lock:
            state.status = RunStatus.NEED_HUMAN
            state.final_text = reason
            await self._emit(state, EventKind.HUMAN_REQUESTED, {"reason": reason})
            await self._save_checkpoint(state)

            loop = asyncio.get_running_loop()
            fut: asyncio.Future[str] = loop.create_future()
            self._pending_humans[state.run_id] = fut
            try:
                text = await fut
            finally:
                self._pending_humans.pop(state.run_id, None)
                if not state.is_terminal:
                    state.status = RunStatus.RUNNING
                    await self.store.save_run_summary(state)
            await self._emit(
                state,
                EventKind.USER_MESSAGE,
                {"turn": state.turn, "text": text, "human_input": True},
            )
            if not state.is_terminal:
                await self._save_checkpoint(state)
            return {"action": "accept", "content": {"response": text}}

    def _cancel_pending_futures(self, run_id: str) -> None:
        for fut_map in (self._pending_approvals, self._pending_humans):
            fut = fut_map.pop(run_id, None)
            if fut is not None and not fut.done():
                fut.cancel()

    async def _emit(self, state: RunState, kind: EventKind, payload: dict[str, Any]) -> RunEvent:
        event = await self.store.append_event(state.run_id, kind, payload)
        state.last_event_seq = event.seq
        await self.event_bus.publish(event)
        return event

    async def _save_checkpoint(self, state: RunState) -> None:
        cp = Checkpoint(
            run_id=state.run_id,
            turn=state.turn,
            event_seq=state.last_event_seq,
            status=state.status,
            state_snapshot=snapshot_run(state),
            context_manifest={"turn": state.turn, "acp_profile": self.profile_id},
        )
        await self.store.save_checkpoint(cp)
        await self._emit(
            state,
            EventKind.CHECKPOINT_SAVED,
            {"turn": cp.turn, "event_seq": cp.event_seq, "status": cp.status.value},
        )


def _extract_latest_user(state: RunState) -> tuple[str, str, list[Any]]:
    user_msgs = [m for m in state.messages if m.role == "user"]
    latest = user_msgs[-1] if user_msgs else None
    if latest is None:
        return "", "", []
    prompt_text = latest.plain_text()
    display_prompt = str(latest.metadata.get("display_prompt") or prompt_text)
    raw_att = latest.metadata.get("attachments")
    attachments = list(raw_att) if isinstance(raw_att, list) else []
    return prompt_text, display_prompt, attachments


def _build_prompt_blocks(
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


def _extract_chunk_text(update: Mapping[str, Any]) -> str:
    content = update.get("content")
    if isinstance(content, Mapping) and content.get("type") == "text":
        val = content.get("text")
        return str(val) if isinstance(val, str) else ""
    return ""


def _usage_from_acp(report: Any) -> TokenUsage:
    if report is None:
        return TokenUsage()
    return TokenUsage(
        input_tokens=int(report.input_tokens),
        output_tokens=int(report.output_tokens),
        cached_tokens=int(report.cached_read_tokens),
        reasoning_tokens=int(report.thought_tokens),
    )


def _select_permission_outcome(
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
