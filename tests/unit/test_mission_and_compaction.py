"""Tests for unlimited-turn default, Living Mission Ledger, phase-boundary folding, archive recall, active-model semantic compaction, and stagnation nudge."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from nanotask.app import HostConfig, HostRegistry, RunSupervisor, coding_harness
from nanotask.core import (
    BudgetTracker,
    CancellationToken,
    EventKind,
    ImagePart,
    Message,
    PromptContext,
    ProviderResponse,
    ReplayProvider,
    RunBudget,
    RunCancelledError,
    RunEngine,
    RunState,
    RunStatus,
    ToolCall,
    ToolRegistry,
    ToolResult,
)
from nanotask.packs.context import (
    CacheFirstContextAssembler,
    MissionLedger,
    build_structured_handoff,
    semantic_compact_with_provider,
)
from nanotask.packs.context.mission import apply_mission_update
from nanotask.packs.guardrails import AntiThrashHook
from nanotask.providers import OpenAIProvider
from nanotask.providers.base import ProviderTransportError
from nanotask.server import ControlPlaneHub
from nanotask.storage import InMemoryStore, SQLiteStore


def test_default_budget_has_unlimited_turns() -> None:
    budget = RunBudget()
    assert budget.max_turns == 0
    tracker = BudgetTracker(budget)
    tracker.check_before_turn(150)  # Must never fail when max_turns == 0
    assert "/0" not in tracker.meter_line()


async def test_mission_update_phase_fold_and_archive_recall(tmp_path: Path) -> None:
    provider = ReplayProvider([
        ProviderResponse(
            text="",
            tool_calls=(
                ToolCall(
                    id="c1",
                    name="mission_update",
                    arguments={
                        "goal": "Reverse-engineer custom framing protocol",
                        "phases": [
                            {"id": "p1", "title": "Locate entry", "status": "completed", "outcome": "Found sub_104A20"},
                            {"id": "p2", "title": "Verify key schedule", "status": "in_progress", "objective": "Extract 256B table"},
                            {"id": "p3", "title": "Bit-exact Python script", "status": "planned"},
                        ],
                        "add_discoveries": [
                            {"fact": "Header magic is 0x00020100", "evidence": "cap.bin:0x00", "status": "verified"}
                        ],
                        "add_dead_ends": ["Not standard PKCS7 padding"],
                        "open_questions": ["Does IV rotate per packet?"],
                        "replan_reason": "Inserted key-table extraction phase after finding dynamic S-Box",
                        "fold_completed_phase": True,
                        "fold_summary": "Phase 1 finished cleanly; moving to Phase 2.",
                    },
                ),
            ),
        ),
        ProviderResponse(
            text="",
            tool_calls=(
                ToolCall(id="c2", name="search_run_archive", arguments={"query": "UNIQUE_EXPLORE_MARKER_77"}),
            ),
        ),
        ProviderResponse(text="Mission updated, phase folded, and archive searched."),
    ])

    db = tmp_path / "nanotask.db"
    harness = coding_harness(tmp_path, provider=provider, store=SQLiteStore(db))
    hub = ControlPlaneHub(
        harness=harness,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(tmp_path))], discover_ssh_config=False),
    )
    hub.projection.register_run("run_m1", "th_m1", host_id="local", workspace=str(tmp_path), prompt="Explore protocol")

    # Seed earlier exploratory messages so folding archives them to disk
    seed_history = [
        Message.user("Initial exploration note: UNIQUE_EXPLORE_MARKER_77 found at offset 0x44", turn=0),
        Message.assistant("Checked offset 0x44", turn=0),
    ]
    handle = harness.start(
        "Continue protocol analysis",
        run_id="run_m1",
        thread_id="th_m1",
        prior_messages=seed_history,
    )
    res = await handle.wait()
    assert res.status.value == "completed"

    rv = hub.projection.snapshot.runs["run_m1"]
    assert rv.mission is not None
    assert rv.mission.goal == "Reverse-engineer custom framing protocol"
    assert len(rv.mission.phases) == 3
    assert rv.mission.phases[0].status == "completed"
    assert rv.mission.phases[1].status == "in_progress"
    assert rv.mission.discoveries[0].fact == "Header magic is 0x00020100"
    assert "Not standard PKCS7 padding" in rv.mission.dead_ends
    assert len(rv.mission.replan_log) == 1

    # Verify search_run_archive recalled the folded turn!
    search_tc = next(tc for tc in rv.tool_calls if tc.name == "search_run_archive")
    search_out = json.loads(search_tc.output)
    assert len(search_out["hits"]) >= 1
    assert "UNIQUE_EXPLORE_MARKER_77" in search_out["hits"][0]["snippet"]


async def test_phase_fold_preserves_goal_and_responses_call_batch() -> None:
    image = ImagePart(path="screen.png", data_b64="AA==")
    calls = (ToolCall(id="c1", name="mission_update"), ToolCall(id="c2", name="read"))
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
        assert [i["call_id"] for i in items[1:5]] == ["c1", "c2", "c1", "c2"]
        return httpx.Response(200, content=b'data: {"type":"response.output_text.delta","delta":"ok"}\n\n')

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAIProvider(base_url="https://mock.local/v1", api_surface="responses", client=client)
        assert (await provider.complete("", folded, [], ephemeral_tail=["meter"])).text == "ok"

    folded.append(Message.assistant("Next phase", turn=4))
    again = build_structured_handoff(folded, tail_turns=1)
    assert again[0].plain_text().count("Current goal") == 1
    assert image in again[0].parts
    assert [m.turn for m in again] == [4, 4]


def test_mission_shorthand_phase_state_labels() -> None:
    ledger = MissionLedger()
    apply_mission_update(ledger, phases=[
        "1. Repo map + tech stack [done]", "[in progress] Phase 2", "[ACTIVE] Review",
        "Verify [in_progress]", "Deploy [completed]", "[skipped] Optional", "Later [planned]", "No tag",
    ])
    assert [(p.title, p.status) for p in ledger.phases] == [
        ("1. Repo map + tech stack", "completed"), ("Phase 2", "in_progress"), ("Review", "in_progress"),
        ("Verify", "in_progress"), ("Deploy", "completed"), ("Optional", "skipped"),
        ("Later", "planned"), ("No tag", "planned"),
    ]


async def test_active_model_semantic_compaction_enriches_mission_ledger(tmp_path: Path) -> None:
    compactor = ReplayProvider([
        ProviderResponse(
            text=json.dumps({
                "new_discoveries": [
                    {"fact": "XOR key is 4 bytes LE 0xDEADBEEF", "evidence": "trace:0x68264", "status": "verified"}
                ],
                "new_dead_ends": ["Ruled out ChaCha20 in outer layer"],
                "open_questions": ["Confirm checksum polynomial"],
                "wip_summary": "Ready to test full packet decryption.",
            })
        )
    ])
    mission = MissionLedger(goal="Decrypt inner_pt")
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
        mission=mission,
        tail_turns=2,
        artifacts_dir=tmp_path,
        run_id="run_sem",
        current_turn=6,
    )
    assert diagnostic == {"status": "applied"}
    assert any("0xDEADBEEF" in d.fact for d in mission.discoveries)
    assert "Ruled out ChaCha20 in outer layer" in mission.dead_ends
    assert any("Ready to test full packet decryption." in m.plain_text() for m in folded)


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


async def test_stagnation_nudge_reminds_without_aborting() -> None:
    hook = AntiThrashHook(stagnation_nudge_turns=5)
    state = RunState(run_id="r_stag", thread_id="t_stag")
    state.turn = 6
    ctx = PromptContext(system_prompt="", messages=[], tool_specs=[], ephemeral_tail=[])
    dec = await hook.before_model(state, ctx)
    assert dec.action.value == "allow"
    assert any("Progress Check" in line for line in ctx.ephemeral_tail)


async def test_anti_thrash_counts_errors_per_turn_and_resets_after_need_human() -> None:
    from nanotask.core import ToolCall, ToolResult

    hook = AntiThrashHook(max_consecutive_errors=2)
    state = RunState(run_id="r_thrash", thread_id="t_thrash")
    state.turn = 1
    # 4 parallel failing calls in Turn 1 must count as 1 failing turn, not 4!
    for i in range(4):
        await hook.after_tool(state, ToolCall(f"c{i}", "edit", {"n": i}), ToolResult.error("boom"))
    assert state.pack_data["guardrails"]["error_streak"] == 1
    assert (await hook.before_tool(state, ToolCall("c_next", "apply_patch", {}))).action.value == "allow"

    # Second consecutive failing turn hits threshold -> need_human AND resets streak so resume works!
    state.turn = 2
    await hook.after_tool(state, ToolCall("c_t2", "apply_patch", {}), ToolResult.error("boom2"))
    paused = await hook.before_tool(state, ToolCall("c_t3", "apply_patch", {}))
    assert paused.action.value == "need_human"
    assert state.pack_data["guardrails"]["error_streak"] == 0
    assert (await hook.before_tool(state, ToolCall("c_resume", "apply_patch", {}))).action.value == "allow"


async def test_richer_context_defaults_keep_working_memory_and_multi_turn_tail(tmp_path: Path) -> None:
    from nanotask.packs.context import ContextPack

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
    offload_hook = hooks[1]
    state = RunState(run_id="r_rich", thread_id="t_rich", messages=[
        Message.user("goal", pinned=True),
        *(Message.assistant(f"step {t}", turn=t) for t in range(1, 10)),
    ])
    medium_res = ToolResult.ok("X" * 30_000, call_id="c_med", name="read")
    dec = await offload_hook.after_tool(state, ToolCall("c_med", "read"), medium_res)
    assert dec.action.value == "allow"

    mission_tool = reg.get("mission_update")
    assert mission_tool is not None
    from nanotask.core import ToolContext

    res = await mission_tool.execute(
        {"phases": [{"id": "p1", "title": "done", "status": "completed"}], "fold_completed_phase": True},
        ToolContext(run_id="r_rich", turn=10, call_id="c_fold", cancel=CancellationToken(), state=state),
    )
    assert json.loads(res.plain_text())["folded"] is True
    kept_turns = sorted({m.turn for m in state.messages if m.role == "assistant"})
    assert kept_turns == [4, 5, 6, 7, 8, 9]

    search_tool = reg.get("search_run_archive")
    assert search_tool is not None
    sres = await search_tool.execute(
        {"query": "step", "limit": 2},
        ToolContext(run_id="r_rich", turn=10, call_id="c_search", cancel=CancellationToken(), state=state),
    )
    assert not sres.is_error
    assert len(json.loads(sres.plain_text())["hits"]) == 2

