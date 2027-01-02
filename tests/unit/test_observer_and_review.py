"""Unit tests for independent Chinese ObserverService and zero-pollution Side-Review pause/chat/resolve."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from nanotask.app import HarnessBuilder, HostConfig, HostRegistry, RunSupervisor
from nanotask.core import ProviderResponse, ReplayProvider, ToolCall, tool
from nanotask.server import ControlPlaneHub
from nanotask.server.observer import ObserverService
from nanotask.storage import SQLiteStore


@pytest.mark.asyncio
async def test_observer_service_generates_chinese_report_without_polluting_main_run(tmp_path: Path) -> None:
    main_provider = ReplayProvider([
        ProviderResponse(text="", tool_calls=(ToolCall("c1", "write_stub", {"path": "foo.py"}),)),
        ProviderResponse(text="Finished patching foo.py"),
    ])
    observer_provider = ReplayProvider([
        ProviderResponse(
            text=json.dumps({
                "current_action": "正在修改 foo.py 以修复兼容问题",
                "decisions_and_deviations": ["方案未提及 fallback，模型临时选择了局部重写"],
                "file_intents": ["foo.py：调整解析入口"],
                "risk_level": "warn",
                "risk_note": "临时改变了原有默认分支，建议确认是否符合预期。",
            }, ensure_ascii=False)
        ),
    ])

    @tool(name="write_stub", description="stub write")
    async def write_stub(path: str) -> str:
        return f"wrote {path}"

    store = SQLiteStore(tmp_path / "obs.sqlite3")
    harness = HarnessBuilder().with_store(store).with_tool(write_stub).with_provider(main_provider).build()
    hub = ControlPlaneHub(
        harness=harness,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(tmp_path))], discover_ssh_config=False),
    )
    # Attach explicit observer provider for offline deterministic testing
    hub.observer = ObserverService(hub, emit_event=hub.emit_server_event, provider_override=observer_provider)
    try:
        started = await hub.handle_command({"type": "cmd.run.start", "payload": {"prompt": "Fix foo.py"}})
        rid = str(started["run_id"])
        handle = hub.supervisor.get(rid)
        assert handle is not None
        await handle.wait()
        await asyncio.sleep(0.05)

        watch = hub.observer._watches.get(rid)
        assert watch is not None and watch.task is not None
        await watch.task

        rv = hub.projection.snapshot.runs[rid]
        assert rv.observer is not None
        assert rv.observer.status == "ready"
        assert rv.observer.risk_level == "warn"
        assert "foo.py" in rv.observer.current_action
        assert len(rv.observer.decisions_and_deviations) == 1
        assert rv.observer.node_count >= 1
        # Zero pollution: main RunState messages only contain user + assistant + tool
        assert all("旁观监工" not in m.plain_text() for m in handle.state.messages)
    finally:
        await hub.close()
        store.close()


@pytest.mark.asyncio
async def test_shared_memory_graph_fts5_temporal_refutation_and_working_agent_recall(tmp_path: Path) -> None:
    from nanotask.app import coding_harness
    from nanotask.storage import MemoryGraphStore, normalize_graph_scope

    graph = MemoryGraphStore(tmp_path / "mem.sqlite3")
    scope = normalize_graph_scope("local", str(tmp_path))
    try:
        # 1. Auditor compiles a goal, an initial hypothesis, a failed attempt, a refutation, and a reusable pitfall
        nodes1, edges1 = await graph.apply_patch(
            scope=scope,
            run_id="run_prev",
            thread_id="th_1",
            add_nodes=[
                {"ref": "g1", "kind": "goal", "status": "active", "title": "修复 WKWebView 白屏", "source_turns": [1]},
                {"ref": "a1", "kind": "attempt", "status": "failed", "title": "尝试运行时 remount / 为 RW", "detail": "在 guest 中调用 mount MNT_UPDATE 失败", "keywords": ["remount", "MNT_RDONLY", "挂载"], "files": ["app_launch.c"], "source_turns": [181]},
                {"ref": "o1", "kind": "obstacle", "status": "verified", "title": "根分区以 MNT_RDONLY 封锁导致 errno=14", "detail": "app_launch.c 第593行已将根目录重挂载只读", "keywords": ["MNT_RDONLY", "errno=14", "只读"], "files": ["app_launch.c"], "source_turns": [181, 183]},
                {"ref": "f1", "kind": "finding", "status": "verified", "title": "必须在 MNT_RDONLY 前完成 LaunchServices 初始化", "keywords": ["LaunchServices", "app_launch.c", "lsd"], "files": ["app_launch.c"], "source_turns": [183]},
                {"ref": "p1", "kind": "pitfall", "status": "verified", "title": "不要在运行时尝试 remount 根目录", "detail": "应直接修改 app_launch.c 的启动挂载顺序，不要在运行期强行 remount /", "keywords": ["remount", "MNT_RDONLY", "app_launch.c", "避坑"], "files": ["app_launch.c"], "source_turns": [181, 183]},
            ],
            add_edges=[
                {"src": "g1", "dst": "a1", "kind": "spawns"},
                {"src": "a1", "dst": "o1", "kind": "blocked_by", "note": "errno=14"},
                {"src": "f1", "dst": "a1", "kind": "refutes", "note": "运行时修改路线已证伪"},
                {"src": "o1", "dst": "p1", "kind": "yields_pitfall"},
            ],
        )
        assert len(nodes1) >= 5 and len(edges1) == 4
        # Temporal invalidation: refutes edge automatically marks a1 as refuted while preserving it
        attempt_node = next(n for n in (await graph.get_graph(scope=scope))["nodes"] if "remount / 为 RW" in n["title"])
        assert attempt_node["status"] == "refuted"

        # 2. Pure SQLite FTS5 + CJK search works with zero vector embeddings
        zh_hits = await graph.search("挂载", scope=scope)
        assert zh_hits["returned"] >= 1
        code_hits = await graph.search("MNT_RDONLY", scope=scope)
        assert code_hits["returned"] >= 2
        # Unrelated query MUST return 0 matches (verified/pitfall bonuses must not cause false matches)
        miss_hits = await graph.search("completely_unrelated_xyz_token", scope=scope)
        assert miss_hits["returned"] == 0 and miss_hits["total_matches"] == 0
        pitfall_id = next(n["id"] for n in code_hits["nodes"] if n["kind"] == "pitfall")

        # Auto-correction of inverted edge direction (obstacle --blocked_by--> attempt -> attempt --blocked_by--> obstacle)
        _, corr_edges = await graph.apply_patch(
            scope=scope,
            run_id="run_prev",
            thread_id="th_1",
            add_nodes=[
                {"ref": "a2", "kind": "attempt", "title": "尝试2", "source_turns": [190]},
                {"ref": "o2", "kind": "obstacle", "title": "障碍2", "source_turns": [190]},
            ],
            add_edges=[{"src": "o2", "dst": "a2", "kind": "blocked_by"}],
        )
        assert len(corr_edges) == 1
        g_after = await graph.get_graph(scope=scope)
        kinds_by_id = {n["id"]: n["kind"] for n in g_after["nodes"]}
        assert kinds_by_id[corr_edges[0].src_id] == "attempt"
        assert kinds_by_id[corr_edges[0].dst_id] == "obstacle"

        # 3. Working agent in a fresh session gets Block-2 directory hook and actively queries memory_search + memory_trace
        worker_provider = ReplayProvider([
            ProviderResponse(
                text="",
                tool_calls=(
                    ToolCall("m1", "memory_search", {"query": "MNT_RDONLY", "scope": "project"}),
                    ToolCall("m2", "memory_trace", {"node_id": pitfall_id, "depth": 2}),
                ),
            ),
            ProviderResponse(text="Recalled prior pitfall and causal chain cleanly."),
        ])
        harness = coding_harness(
            tmp_path,
            provider=worker_provider,
            memory_graph=graph,
            memory_scope=scope,
        )
        assert "[Shared Memory Graph]" in harness.system_prompt
        res = await harness.run("Fix LaunchServices in app_launch.c")
        assert res.status.value == "completed"
        # Turn 1 received Block-2 directory index without polluting Block 0
        assert any("Shared Memory Graph Index" in t for t in worker_provider.calls[0].ephemeral_tail)
        # Turn 2 saw the search + trace tool outputs containing the verified pitfall & refuted attempt
        tool_texts = "\n".join(m.plain_text() for m in worker_provider.calls[1].messages if m.role == "tool")
        assert "不要在运行时尝试 remount 根目录" in tool_texts
        assert "yields_pitfall" in tool_texts
    finally:
        graph.close()


@pytest.mark.asyncio
async def test_side_review_pause_chat_and_three_resolutions_zero_pollution(tmp_path: Path) -> None:
    gate = asyncio.Event()

    @tool(name="slow_step", description="slow step", read_only=False)
    async def slow_step() -> str:
        gate.set()
        await asyncio.sleep(0.15)
        return "step ok"

    main_provider = ReplayProvider([
        ProviderResponse(text="", tool_calls=(ToolCall("s1", "slow_step"),)),
        ProviderResponse(text="continued cleanly"),
        ProviderResponse(text="steered cleanly"),
        ProviderResponse(text="rewound cleanly"),
    ])

    store = SQLiteStore(tmp_path / "rev.sqlite3")
    harness = HarnessBuilder().with_store(store).with_tool(slow_step).with_provider(main_provider).build()
    hub = ControlPlaneHub(
        harness=harness,
        supervisor=RunSupervisor(),
        hosts=HostRegistry([HostConfig(id="local", mode="local", workspace=str(tmp_path))], discover_ssh_config=False),
    )
    try:
        # 1. Start run and pause cooperatively after slow_step finishes
        started = await hub.handle_command({"type": "cmd.run.start", "payload": {"prompt": "Original task"}})
        rid = str(started["run_id"])
        await asyncio.wait_for(gate.wait(), timeout=2.0)

        paused = await hub.handle_command({"type": "cmd.observer.pause_and_review", "payload": {"run_id": rid}})
        assert paused["ok"] is True
        rv = hub.projection.snapshot.runs[rid]
        assert rv.status == "need_human"
        assert rv.side_review is not None and rv.side_review.status == "active"

        # 2. Conduct isolated side-review chat (uses ReplayProvider's next response)
        await hub.handle_command({
            "type": "cmd.observer.review_chat",
            "payload": {"run_id": rid, "text": "这个改动安全吗？"},
        })
        rv = hub.projection.snapshot.runs[rid]
        assert rv.side_review is not None
        assert len(rv.side_review.messages) == 2
        assert rv.side_review.messages[0].text == "这个改动安全吗？"

        # 3. Resolve with resume_keep -> zero side-chat text enters main RunState!
        await hub.handle_command({
            "type": "cmd.observer.resolve_review",
            "payload": {"run_id": rid, "action": "resume_keep"},
        })
        handle = hub.supervisor.get(rid)
        assert handle is not None
        final_res = await handle.wait()
        assert final_res.status.value == "completed"
        assert not any("这个改动安全吗" in m.plain_text() for m in handle.state.messages)

        # 4. Rewind & replan forks a clean thread at Turn 0 with the refined instruction
        rewound = await hub.handle_command({
            "type": "cmd.observer.resolve_review",
            "payload": {
                "run_id": rid,
                "action": "rewind_replan",
                "at_turn": 0,
                "instruction": "改用方案B实现",
            },
        })
        assert rewound["ok"] is True
        assert rewound["rewound_to_turn"] == 0
        new_rid = str(rewound["run_id"])
        new_handle = hub.supervisor.get(new_rid)
        assert new_handle is not None
        await new_handle.wait()
        assert any(m.plain_text() == "改用方案B实现" for m in new_handle.state.messages)
        assert not any("这个改动安全吗" in m.plain_text() for m in new_handle.state.messages)
    finally:
        await hub.close()
        store.close()


@pytest.mark.asyncio
async def test_recovery_allows_observer_event_before_checkpoint_saved(tmp_path: Path) -> None:
    from nanotask.app.recovery import load_recovery_state
    from nanotask.core import Checkpoint, EventKind, RunState, RunStatus
    from nanotask.core.checkpoint import snapshot_run

    store = SQLiteStore(tmp_path / "rec_obs.sqlite3")
    try:
        state = RunState(run_id="run_obs_rec", thread_id="th_1", status=RunStatus.RUNNING, turn=24)
        e1 = await store.append_event("run_obs_rec", EventKind.TOOL_COMPLETED, {"call_id": "c1", "tool": "exec", "output": "ok"})
        await store.save_checkpoint(
            Checkpoint(
                run_id="run_obs_rec",
                turn=24,
                event_seq=e1.seq,
                status=RunStatus.RUNNING,
                state_snapshot=snapshot_run(state),
            )
        )
        # Asynchronous observer event lands right between tool.completed and checkpoint.saved
        await store.append_event("run_obs_rec", EventKind.OBSERVER_UPDATED, {"status": "analyzing", "turn": 24})
        await store.append_event("run_obs_rec", EventKind.CHECKPOINT_SAVED, {"turn": 24, "event_seq": e1.seq})
        await store.append_event("run_obs_rec", EventKind.TURN_STARTED, {"turn": 25})
        await store.append_event("run_obs_rec", EventKind.ERROR_RAISED, {"kind": "ProviderError", "message": "safety"})
        await store.append_event("run_obs_rec", EventKind.RUN_FINISHED, {"status": "failed", "outcome": "failure", "error": "safety"})

        recovered = await load_recovery_state(store, "run_obs_rec")
        assert recovered.turn == 24
        assert recovered.last_event_seq == 6
    finally:
        store.close()
