"""Decoupled, read-only ObserverService that compiles RunEvents into the shared SQLite Memory Graph."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, cast

from nanotask.core import EventKind, Message, Provider, ReplayProvider, RunEvent, utc_now_iso
from nanotask.providers import AntigravityProvider, OpenAIProvider
from nanotask.server.protocol import ObserverReportView, ObserverSettingsView, RunView
from nanotask.storage import normalize_graph_scope

if TYPE_CHECKING:
    from nanotask.server.hub import ControlPlaneHub

_WRITE_TOOLS = frozenset({"write", "edit", "apply_patch", "move", "delete", "host_transfer"})
_FAST_ANTIGRAVITY_MODELS = (
    "gemini-3-flash",
    "gemini-2.5-flash",
    "gemini-2.5-flash-thinking",
    "gemini-4-neon-low",
    "gemini-4-carbon-low",
)

_OBSERVER_SYSTEM_PROMPT = (
    "你是 NanoTask 的「独立旁观审计与记忆图谱编译器」（后台只读旁观，不干扰主 Agent）。\n"
    "你的双重职责：\n"
    "1) 用高信噪比的简体中文实时总结主 Agent 此刻在干嘛、是否偏离原方案；\n"
    "2) 把增量事件编译为【增量因果记忆图谱补丁】（Append-Only，绝不丢失历史步骤），供人类追溯与主 Agent 后续查历史避坑。\n"
    "节点类型 kind 仅限 5 种：goal(目标/阶段), attempt(尝试/改动), obstacle(报错/撞墙), finding(已证实根因/结论), pitfall(可跨会话复用的避坑经验)。\n"
    "节点状态 status：active | succeeded | failed | deviated(方案外擅自绕路) | verified | refuted | superseded。\n"
    "因果边 kind（严格遵守 src -> dst 方向）：\n"
    "  - spawns: goal -> attempt 或 attempt -> 子步骤\n"
    "  - blocked_by: attempt -> obstacle（尝试受阻于某个报错/障碍）\n"
    "  - pivots_to: 旧attempt -> 新attempt\n"
    "  - confirms / refutes: 新finding/attempt -> 旧finding/attempt（refutes 会把旧节点标为已证伪）\n"
    "  - yields_pitfall: obstacle/attempt -> pitfall\n"
    "  - relates_to: 其它关联\n"
    "严格只输出合法 JSON 对象：\n"
    "{\n"
    '  "current_action": "1-2句简体中文，概括此刻动作（若出现 [RUN FINISHED status=failed] 或 [ERROR]，必须如实报告失败与原因，严禁虚报完成！）",\n'
    '  "decisions_and_deviations": ["本轮或近期关键决策/方案外绕路（最多5条）"],\n'
    '  "file_intents": ["文件路径：修改或排查意图（最多6条）"],\n'
    '  "risk_level": "ok | warn | alert",\n'
    '  "risk_note": "无风险留空；有失败/拦截/Traceback/偏离/死循环时用1句直白提醒",\n'
    '  "add_nodes": [\n'
    '    {"ref": "n1", "kind": "attempt|obstacle|finding|pitfall|goal", "status": "active|succeeded|failed|deviated|verified", '
    '"title": "简明中文标题", "detail": "根因/做法/避坑建议", "keywords": ["中英双语关键词", "函数名或错误码"], '
    '"files": ["涉及路径"], "source_turns": [12]}\n'
    "  ],\n"
    '  "update_nodes": [{"id": "已有节点真实ID", "status": "succeeded|failed|verified|refuted", "detail": "补充结论"}],\n'
    '  "add_edges": [{"src": "已有ID或ref", "dst": "已有ID或ref", "kind": "blocked_by|pivots_to|refutes|confirms|yields_pitfall|spawns", "note": "简短因果说明"}]\n'
    "}\n"
    "规则：1) 同一阶段/同一编译验证或同一根因请用 update_nodes 合并更新已有节点，切勿反复新增近义重复节点；"
    "2) 若工具输出含 [stderr]/Traceback 或出现 [ERROR]/[RUN FINISHED status=failed]，严禁把 goal 标为 succeeded，必须记录 obstacle 并设为 warn/alert。"
)


@dataclass(slots=True)
class _RunWatchState:
    last_observed_seq: int = 0
    last_observed_turn: int = 0
    last_run_at: float = 0.0
    error_streak: int = 0
    pending_write: bool = False
    pending_recheck: bool = False
    task: asyncio.Task[None] | None = None
    buffered: list[RunEvent] = field(default_factory=list)


def _extract_failure_error(run: RunView, batch: Sequence[RunEvent]) -> str | None:
    if run.status in {"failed", "interrupted"} and run.error:
        return str(run.error)
    failed_events = [
        e
        for e in reversed(batch)
        if e.kind == EventKind.ERROR_RAISED
        or (e.kind == EventKind.RUN_FINISHED and str(e.payload.get("status") or "") in {"failed", "interrupted"})
    ]
    if not failed_events and run.status not in {"failed", "interrupted"}:
        return None
    for e in failed_events:
        msg = str(e.payload.get("message") or e.payload.get("error") or "")
        if msg:
            return msg
    return f"status={run.status}"


def _build_observer_report(
    parsed: Mapping[str, Any],
    run: RunView,
    batch: Sequence[RunEvent],
    *,
    model_name: str,
    counts: Mapping[str, int],
    prev_graph_version: int,
) -> ObserverReportView:
    current_action = str(parsed.get("current_action") or "").strip()
    risk = str(parsed.get("risk_level") or "ok").strip().lower()
    if risk not in {"ok", "warn", "alert"}:
        risk = "ok"
    risk_note = str(parsed.get("risk_note") or "").strip()
    failure_err = _extract_failure_error(run, batch)
    if failure_err is not None:
        risk = "alert"
        if failure_err[:40] not in risk_note:
            risk_note = f"任务异常终止：{failure_err[:220]}"
        if not current_action or any(w in current_action for w in ("完成", "收尾", "成功")):
            current_action = f"任务在第 {run.turn} 轮因异常终止（status={run.status}），等待人工决定恢复或调整方向。"
    return ObserverReportView(
        seq=batch[-1].seq,
        turn=run.turn,
        updated_at=utc_now_iso(),
        model=model_name,
        status="ready",
        current_action=current_action,
        decisions_and_deviations=[
            str(x).strip() for x in (parsed.get("decisions_and_deviations") or []) if str(x).strip()
        ][:8],
        file_intents=[
            str(x).strip() for x in (parsed.get("file_intents") or []) if str(x).strip()
        ][:8],
        risk_level=cast(Literal["ok", "warn", "alert"], risk),
        risk_note=risk_note,
        last_error="",
        node_count=counts["node_count"],
        pitfall_count=counts["pitfall_count"],
        deviation_count=counts["deviation_count"],
        obstacle_count=counts["obstacle_count"],
        graph_version=prev_graph_version + 1,
    )


def pick_observer_model(hub: ControlPlaneHub, cfg: ObserverSettingsView) -> str:
    explicit = cfg.model.strip()
    if explicit:
        return explicit
    prov = hub._settings.provider
    if hub._settings.execution_mode == "provider" and prov.kind == "antigravity":
        avail = set(prov.available_models)
        for cand in _FAST_ANTIGRAVITY_MODELS:
            if cand in avail:
                return cand
        return prov.model
    return hub._settings.active_model()


def clone_observer_provider(
    base: Provider | None, target_model: str
) -> tuple[Provider | None, bool]:
    if base is None:
        return None, False
    if isinstance(base, ReplayProvider):
        return None, False
    chosen = target_model.strip()
    if not chosen:
        return base, False
    with_model_fn = getattr(base, "with_model", None)
    if callable(with_model_fn):
        cloned: Any = with_model_fn(chosen)
        owns = cloned is not base
        if isinstance(cloned, AntigravityProvider):
            cloned.reasoning_effort = "low"
        elif isinstance(cloned, OpenAIProvider) and cloned.reasoning_effort not in {"off", "minimal", "low"}:
            cloned.reasoning_effort = "low"
        return cast(Provider, cloned), owns
    return base, False


def _extract_json_object(text: str) -> dict[str, Any] | None:
    s = text.strip()
    if "```" in s:
        for chunk in s.split("```"):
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
    except ValueError:
        return None


def _summarize_events(events: list[RunEvent]) -> tuple[str, list[int]]:
    lines: list[str] = []
    turns: set[int] = set()
    for ev in events[-36:]:
        p = ev.payload
        k = ev.kind
        tval = p.get("turn")
        if isinstance(tval, int) and tval > 0:
            turns.add(tval)
        if k == EventKind.TURN_STARTED:
            lines.append(f"--- Turn {tval} ---")
        elif k == EventKind.MODEL_COMPLETED:
            rs = str(p.get("reasoning_summary") or "").strip()[:700]
            txt = str(p.get("text") or "").strip()[:500]
            tcs = p.get("tool_calls") or []
            if rs:
                lines.append(f"[思考] {rs}")
            if txt:
                lines.append(f"[回复] {txt}")
            if tcs:
                lines.append(f"[调用工具] {', '.join(str(x) for x in tcs)}")
        elif k == EventKind.TOOL_STARTED:
            args = p.get("arguments") or {}
            compact_args = {
                ak: (str(av)[:180] if isinstance(av, str) else av)
                for ak, av in (args.items() if isinstance(args, Mapping) else ())
                if ak in {"path", "host", "command", "cwd", "role", "scope", "action", "query"}
            }
            lines.append(f"-> {p.get('tool')} {json.dumps(compact_args, ensure_ascii=False)}")
        elif k == EventKind.TOOL_COMPLETED:
            err = " [ERROR]" if p.get("is_error") else ""
            full_out = str(p.get("output") or p.get("preview") or "")
            out = full_out[:400]
            stderr_idx = full_out.find("[stderr]")
            if stderr_idx >= 0 and stderr_idx >= 360:
                out += "\n" + full_out[stderr_idx : stderr_idx + 360]
            lines.append(f"<- {p.get('tool')}{err}: {out}")
        elif k == EventKind.ERROR_RAISED:
            lines.append(f"[ERROR] {p.get('kind') or 'Error'}: {str(p.get('message') or '')[:500]}")
        elif k == EventKind.RUN_FINISHED:
            st_val = str(p.get("status") or "")
            oc_val = str(p.get("outcome") or "")
            er_val = str(p.get("error") or "")[:500]
            lines.append(f"[RUN FINISHED] status={st_val} outcome={oc_val}" + (f" error={er_val}" if er_val else ""))
        elif k == EventKind.ARTIFACT_CREATED and p.get("kind") == "diff":
            data = p.get("data") or {}
            diff = str(data.get("diff") or "")[:360] if isinstance(data, Mapping) else ""
            lines.append(f"[Diff] {p.get('path')}: {diff}")
    return "\n".join(lines), sorted(turns)


def _format_existing_nodes(nodes: list[dict[str, Any]]) -> str:
    if not nodes:
        return "(尚无历史节点，可先创建一个 goal 节点)"
    lines = []
    for n in nodes[-28:]:
        turns = ",".join(f"t{t}" for t in (n.get("source_turns") or [])[:4])
        lines.append(
            f"- [{n['id']}] ({n['kind']}/{n['status']}"
            + (f" {turns}" if turns else "")
            + f") {n['title']}"
        )
    return "\n".join(lines)


class ObserverService:
    """Subscribes to RunEvents asynchronously, updates SQLite Memory Graph, and emits ObserverReportView."""

    def __init__(
        self,
        hub: ControlPlaneHub,
        *,
        emit_event: Callable[[str, EventKind, dict[str, Any]], Awaitable[None]],
        provider_override: Provider | None = None,
    ) -> None:
        self._hub = hub
        self._emit_event = emit_event
        self._provider_override = provider_override
        self._watches: dict[str, _RunWatchState] = {}

    def notify_event(self, event: RunEvent) -> None:
        if event.kind in {
            EventKind.MODEL_DELTA,
            EventKind.CHECKPOINT_SAVED,
            EventKind.HOOK_DECISION,
            EventKind.OBSERVER_UPDATED,
            EventKind.SIDE_REVIEW_UPDATED,
        }:
            return
        cfg = self._hub._settings.observer
        if not cfg.enabled:
            return
        run = self._hub.projection.snapshot.runs.get(event.run_id)
        if run is None or run.parent_run_id is not None:
            return
        if self._provider_override is None:
            base = self._hub.observer_base_provider()
            if base is None or isinstance(base, ReplayProvider):
                return

        ws = self._watches.setdefault(event.run_id, _RunWatchState())
        ws.buffered.append(event)
        if event.kind == EventKind.TOOL_COMPLETED:
            tname = str(event.payload.get("tool") or "")
            if tname in _WRITE_TOOLS:
                ws.pending_write = True
            ws.error_streak = (ws.error_streak + 1) if event.payload.get("is_error") else 0

        self._maybe_schedule(run, ws, cfg, force=(event.kind == EventKind.RUN_FINISHED))

    async def trigger_manual_refresh(self, run_id: str) -> dict[str, Any]:
        run = self._hub.projection.snapshot.runs.get(run_id)
        if run is None:
            raise KeyError(f"unknown run_id: {run_id}")
        ws = self._watches.setdefault(run_id, _RunWatchState())
        if ws.task is not None and not ws.task.done():
            ws.pending_recheck = True
            return {"ok": True, "queued": True}
        ws.task = asyncio.create_task(self._run_once(run_id, ws), name=f"observer-{run_id}")
        return {"ok": True}

    def _maybe_schedule(
        self,
        run: RunView,
        ws: _RunWatchState,
        cfg: ObserverSettingsView,
        *,
        force: bool = False,
    ) -> None:
        if not ws.buffered:
            return
        if ws.task is not None and not ws.task.done():
            if force or ws.pending_write or ws.error_streak >= 2:
                ws.pending_recheck = True
            return

        now = time.monotonic()
        elapsed = now - ws.last_run_at if ws.last_run_at > 0 else cfg.min_interval_seconds
        turn_delta = run.turn - ws.last_observed_turn
        urgent = ws.pending_write or ws.error_streak >= 2
        cadence_hit = turn_delta >= max(1, cfg.turn_interval)
        idle_hit = turn_delta >= 1 and elapsed >= max(5.0, cfg.max_idle_seconds)

        should_run = force or (
            elapsed >= max(2.0, cfg.min_interval_seconds) and (urgent or cadence_hit or idle_hit)
        )
        if should_run:
            ws.task = asyncio.create_task(self._run_once(run.run_id, ws), name=f"observer-{run.run_id}")

    async def _run_once(self, run_id: str, ws: _RunWatchState) -> None:
        cfg = self._hub._settings.observer
        run = self._hub.projection.snapshot.runs.get(run_id)
        if run is None:
            return
        batch = list(ws.buffered)
        if not batch:
            events = await self._hub.harness.store.list_events(run_id, after_seq=ws.last_observed_seq)
            batch = [e for e in events if e.kind not in {EventKind.MODEL_DELTA, EventKind.CHECKPOINT_SAVED}]
        if not batch:
            return

        ws.buffered.clear()
        ws.pending_write = False
        ws.pending_recheck = False
        ws.last_run_at = time.monotonic()

        target_model = pick_observer_model(self._hub, cfg)
        prev = run.observer or ObserverReportView()
        analyzing = prev.model_copy(
            update={"status": "analyzing", "model": target_model, "turn": run.turn, "last_error": ""}
        )
        await self._emit_event(run_id, EventKind.OBSERVER_UPDATED, analyzing.model_dump(mode="json"))

        provider: Provider | None
        owns_provider = False
        if self._provider_override is not None:
            provider = self._provider_override
        else:
            provider, owns_provider = clone_observer_provider(
                self._hub.observer_base_provider(), target_model
            )
        if provider is None:
            return

        try:
            scope = normalize_graph_scope(run.host_id, run.workspace)
            existing_graph = await self._hub.memory_graph.get_graph(run_id=run_id, limit_nodes=60)
            ev_summary, batch_turns = _summarize_events(batch)
            if not batch_turns and run.turn > 0:
                batch_turns = [run.turn]

            prompt_text = (
                f"【用户原始需求】\n{run.user_prompt or '(无)'}\n\n"
                f"【本任务已有图谱节点索引 (可 update_nodes / add_edges 引用真实 ID)】\n"
                f"{_format_existing_nodes(existing_graph['nodes'])}\n\n"
                f"【最新增量事件 (截至 Turn {run.turn})】\n"
                f"{ev_summary}"
            )
            resp = await asyncio.wait_for(
                provider.complete(_OBSERVER_SYSTEM_PROMPT, [Message.user(prompt_text, turn=0)], []),
                timeout=30.0,
            )
            parsed = _extract_json_object(resp.text)
            if parsed is None:
                raise ValueError("Observer returned non-JSON response")

            raw_add = parsed.get("add_nodes")
            raw_upd = parsed.get("update_nodes")
            raw_edges = parsed.get("add_edges")
            add_nodes = [x for x in raw_add if isinstance(x, Mapping)] if isinstance(raw_add, list) else []
            update_nodes = [x for x in raw_upd if isinstance(x, Mapping)] if isinstance(raw_upd, list) else []
            add_edges = [x for x in raw_edges if isinstance(x, Mapping)] if isinstance(raw_edges, list) else []

            # If auditor returned summary without explicit nodes on first step, record a minimal attempt node so history is never blank.
            current_action = str(parsed.get("current_action") or "").strip()
            if not add_nodes and not update_nodes and current_action:
                add_nodes = [{
                    "ref": "auto_step",
                    "kind": "attempt",
                    "status": "deviated" if str(parsed.get("risk_level") or "") in {"warn", "alert"} else "active",
                    "title": current_action[:120],
                    "detail": str(parsed.get("risk_note") or current_action),
                    "source_turns": batch_turns,
                }]

            await self._hub.memory_graph.apply_patch(
                scope=scope,
                run_id=run_id,
                thread_id=run.thread_id,
                add_nodes=add_nodes,
                update_nodes=update_nodes,
                add_edges=add_edges,
                default_turns=batch_turns,
            )
            counts = await self._hub.memory_graph.summarize_counts(run_id=run_id)
            report = _build_observer_report(
                parsed,
                run,
                batch,
                model_name=str(getattr(provider, "model", "") or target_model),
                counts=counts,
                prev_graph_version=prev.graph_version,
            )
            ws.last_observed_seq = batch[-1].seq
            ws.last_observed_turn = run.turn
            await self._emit_event(run_id, EventKind.OBSERVER_UPDATED, report.model_dump(mode="json"))
        except Exception as exc:
            err_report = prev.model_copy(
                update={
                    "status": "error",
                    "model": target_model,
                    "turn": run.turn,
                    "updated_at": utc_now_iso(),
                    "last_error": str(exc),
                }
            )
            await self._emit_event(run_id, EventKind.OBSERVER_UPDATED, err_report.model_dump(mode="json"))
        finally:
            if owns_provider:
                with contextlib.suppress(Exception):
                    await provider.close()
            if ws.pending_recheck and ws.buffered:
                self._maybe_schedule(run, ws, self._hub._settings.observer, force=False)

    async def close(self) -> None:
        tasks = [ws.task for ws in self._watches.values() if ws.task is not None and not ws.task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._watches.clear()
