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
        # Zero pollution: main RunState messages only contain user + assistant + tool
        assert all("旁观监工" not in m.plain_text() for m in handle.state.messages)
    finally:
        await hub.close()
        store.close()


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
