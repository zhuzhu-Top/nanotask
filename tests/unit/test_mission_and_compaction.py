"""Tests for unlimited-turn default, structured handoff, archive recall, active-model semantic compaction, and guardrails."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from nanotask.core import (
    BudgetTracker,
    CancellationToken,
    EventKind,
    ImagePart,
    Message,
    ProviderResponse,
    ReplayProvider,
    RunBudget,
    RunCancelledError,
    RunEngine,
    RunState,
    RunStatus,
    ToolCall,
    ToolContext,
    ToolRegistry,
    ToolResult,
)
from nanotask.packs.context import (
    CacheFirstContextAssembler,
    ContextPack,
    build_structured_handoff,
    semantic_compact_with_provider,
)
from nanotask.packs.guardrails import AntiThrashHook
from nanotask.providers import OpenAIProvider
from nanotask.providers.base import ProviderTransportError
from nanotask.storage import InMemoryStore


def test_default_budget_has_unlimited_turns() -> None:
    budget = RunBudget()
    assert budget.max_turns == 0
    tracker = BudgetTracker(budget)
    tracker.check_before_turn(150)  # Must never fail when max_turns == 0
    assert "/0" not in tracker.meter_line()


async def test_phase_fold_preserves_goal_and_responses_call_batch() -> None:
    image = ImagePart(path="screen.png", data_b64="AA==")
    calls = (ToolCall(id="c1", name="list_dir"), ToolCall(id="c2", name="read"))
    history = [
        Message.user("Previous run goal"), Message.assistant("Previous answer"),
        Message.user("Current goal", parts=(image,), pinned=True),
        Message.assistant(tool_calls=calls, turn=3),
    ]
    folded = build_structured_handoff(history, tail_turns=1)
    folded.extend(Message.tool(ToolResult.ok("ok", call_id=c.id, name=c.name), turn=3) for c in calls)
    assert [m.role for m in folded] == ["user", "assistant", "tool", "tool"]
    assert [m.turn for m in folded] == [3, 3, 3, 3]
    assert folded[0].plain_text().count("Current goal") == 1
    assert "Previous run goal" not in folded[0].plain_text()
    assert image in folded[0].parts

    def respond(request: httpx.Request) -> httpx.Response:
        items = json.loads(request.content)["input"]
        assert [i.get("role") or i["type"] for i in items] == [
            "user", "function_call", "function_call", "function_call_output", "function_call_output", "user",
        ]
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=b"".join([
            b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n',
            b'data: {"type":"response.completed","response":{"status":"completed","output":[],"usage":{"input_tokens":1,"output_tokens":1}}}\n\n',
        ]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAIProvider(base_url="https://mock.local/v1", api_surface="responses", client=client)
        assert (await provider.complete("", folded, [], ephemeral_tail=["meter"])).text == "ok"

    folded.append(Message.assistant("Next phase", turn=4))
    again = build_structured_handoff(folded, tail_turns=1)
    assert again[0].plain_text().count("Current goal") == 1
    assert image in again[0].parts
    assert [m.turn for m in again] == [4, 4]


async def test_active_model_semantic_compaction_extracts_discoveries_and_dead_ends(tmp_path: Path) -> None:
    compactor = ReplayProvider([
        ProviderResponse(
            text=json.dumps({
                "new_discoveries": [
                    {"fact": "XOR key is 4 bytes LE 0xDEADBEEF", "evidence": "trace:0x68264"}
                ],
                "new_dead_ends": ["Ruled out ChaCha20 in outer layer"],
                "open_questions": ["Confirm checksum polynomial"],
                "wip_summary": "Ready to test full packet decryption.",
            })
        )
    ])
    msgs = [
        Message.user("Start analysis", turn=1),
        Message.assistant("Probing outer layer", turn=1),
        Message.user("Found 0xDEADBEEF at 0x68264", turn=2),
        Message.assistant("Testing XOR", turn=2),
        Message.user("Next step", turn=6),
        Message.assistant("Continuing", turn=6),
    ]
    folded, diagnostic = await semantic_compact_with_provider(
        compactor,
        msgs,
        tail_turns=2,
        artifacts_dir=tmp_path,
        run_id="run_sem",
        current_turn=6,
    )
    assert diagnostic == {"status": "applied"}
    handoff = folded[0].plain_text()
    assert "0xDEADBEEF" in handoff
    assert "Ruled out ChaCha20 in outer layer" in handoff
    assert "Ready to test full packet decryption." in handoff


def _long_compaction_state() -> RunState:
    return RunState(turn=6, last_input_tokens=2_000, messages=[
        Message.user("task", pinned=True),
        *(Message.assistant(f"old observation {i}", turn=i) for i in range(1, 5)),
        Message.user("current work", turn=6),
    ])


@pytest.mark.parametrize("invalid_json", [True, False])
async def test_semantic_compaction_failure_is_in_stored_manifest(invalid_json: bool) -> None:
    class Compactor(ReplayProvider):
        async def complete(self, *args: Any, **kwargs: Any) -> ProviderResponse:
            if invalid_json:
                return ProviderResponse(text="{malformed}")
            raise ProviderTransportError("service unavailable", status_code=503)

    store = InMemoryStore()
    engine = RunEngine(provider=ReplayProvider([ProviderResponse(text="done")]), store=store, tools=ToolRegistry(),
                       context_assembler=CacheFirstContextAssembler(context_window_tokens=1_000, tail_turns=2,
                                                                    compaction_provider=Compactor([])))
    state = _long_compaction_state()
    assert (await engine.run(state)).status == RunStatus.COMPLETED
    event = next(e for e in await store.list_events(state.run_id) if e.kind == EventKind.CONTEXT_BUILT)
    assert event.payload["l3_folded"] is True
    diagnostic = event.payload["semantic_compaction"]
    assert diagnostic["status"] == "failed"
    assert diagnostic["kind"] == ("invalid_json" if invalid_json else "ProviderTransportError")
    if not invalid_json:
        assert diagnostic["status_code"] == 503


@pytest.mark.parametrize("error", [RunCancelledError("stop"), asyncio.CancelledError(), RuntimeError("bug")])
async def test_semantic_compaction_propagates_cancellation_and_programming_errors(error: BaseException) -> None:
    token = CancellationToken()

    class Compactor(ReplayProvider):
        async def complete(self, *args: Any, **kwargs: Any) -> ProviderResponse:
            assert kwargs["cancel"] is token
            raise error

    state = _long_compaction_state()
    before = list(state.messages)
    assembler = CacheFirstContextAssembler(context_window_tokens=1_000, tail_turns=2,
                                            compaction_provider=Compactor([]))
    with pytest.raises(type(error)) as caught:
        await assembler.build(state, [], cancel=token)
    assert caught.value is error
    assert state.messages == before


async def test_anti_thrash_counts_errors_per_turn_and_resets_after_need_human() -> None:
    hook = AntiThrashHook(max_consecutive_errors=2)
    state = RunState(run_id="r_thrash", thread_id="t_thrash")
    state.turn = 1
    for i in range(4):
        await hook.after_tool(state, ToolCall(f"c{i}", "edit", {"n": i}), ToolResult.error("boom"))
    assert state.pack_data["guardrails"]["error_streak"] == 1
    assert (await hook.before_tool(state, ToolCall("c_next", "apply_patch", {}))).action.value == "allow"

    state.turn = 2
    await hook.after_tool(state, ToolCall("c_t2", "apply_patch", {}), ToolResult.error("boom2"))
    paused = await hook.before_tool(state, ToolCall("c_t3", "apply_patch", {}))
    assert paused.action.value == "need_human"
    assert state.pack_data["guardrails"]["error_streak"] == 0
    assert (await hook.before_tool(state, ToolCall("c_resume", "apply_patch", {}))).action.value == "allow"


async def test_richer_context_defaults_and_archive_search(tmp_path: Path) -> None:
    pack = ContextPack(artifacts_dir=tmp_path)
    assert pack.offload_threshold_chars == 40_000
    assert pack.assembler.soft_clear_ratio == 0.72
    assert pack.assembler.hard_handoff_ratio == 0.86
    assert pack.assembler.tail_turns == 6

    reg = ToolRegistry()
    hooks: list[Any] = []

    class _Reg:
        def add_tool(self, t: Any) -> None:
            reg.register(t)

        def add_hook(self, h: Any) -> None:
            hooks.append(h)

        def add_verifier(self, _v: Any) -> None:
            pass

        def set_context_assembler(self, _a: Any) -> None:
            pass

        def on_close(self, _cb: Any) -> None:
            pass

    pack.register(_Reg())  # type: ignore[arg-type]
    assert reg.get("mission_update") is None
    offload_hook = hooks[1]
    state = RunState(run_id="r_rich", thread_id="t_rich", messages=[
        Message.user("goal", pinned=True),
        *(Message.assistant(f"step {t}", turn=t) for t in range(1, 10)),
    ])
    medium_res = ToolResult.ok("X" * 30_000, call_id="c_med", name="read")
    dec = await offload_hook.after_tool(state, ToolCall("c_med", "read"), medium_res)
    assert dec.action.value == "allow"

    folded = build_structured_handoff(state.messages, tail_turns=6, artifacts_dir=tmp_path, run_id="r_rich", current_turn=10)
    kept_turns = sorted({m.turn for m in folded if m.role == "assistant"})
    assert kept_turns == [4, 5, 6, 7, 8, 9]

    search_tool = reg.get("search_run_archive")
    assert search_tool is not None
    sres = await search_tool.execute(
        {"query": "step", "limit": 2},
        ToolContext(run_id="r_rich", turn=10, call_id="c_search", cancel=CancellationToken(), state=state),
    )
    assert not sres.is_error
    assert len(json.loads(sres.plain_text())["hits"]) == 2
