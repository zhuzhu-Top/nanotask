from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from nanotask import HarnessBuilder, ProviderResponse, ReplayProvider, ToolCall, tool
from nanotask.app import HostConfig, HostRegistry, RunHandle, coding_harness
from nanotask.core import EventKind
from nanotask.core.cancellation import RunCancelledError
from nanotask.core.protocols import ProviderError
from nanotask.packs.context import CacheFirstContextAssembler
from nanotask.providers import OpenAIProvider
from nanotask.server import ControlPlaneHub
from nanotask.server.protocol import MissionView
from nanotask.storage import SQLiteStore


def cmd(kind: str, **payload: object) -> dict[str, object]:
    return {"type": kind, "payload": payload}


async def test_quick_settings_preserve_auth_and_skip_cached_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = OpenAIProvider(api_key="test-fixture-token")
    hub = ControlPlaneHub(harness=coding_harness(tmp_path, provider=provider))
    settings = hub.projection.snapshot.settings.provider
    settings.available_models = ["fast", "deep"]
    probe = AsyncMock()
    monkeypatch.setattr(hub, "_probe_provider", probe)
    try:
        await hub.handle_command(cmd("cmd.settings.update", model="deep", reasoning_effort="high"))
        assert provider.model == "deep" and provider.reasoning_effort == "high"
        assert provider.configured_key == "test-fixture-token"
        assert settings.available_models == ["fast", "deep"]
        probe.assert_not_awaited()
        for model in ("deepseek-v3", "zhuzhu-deepseek-v4.1-flash", "zhuzhu-glm-5.4", "zhuzhu-kimi-k3.1-pro",
                      "zhuzhu-qwen4-max", "zhuzhu-minimax-m4", "zhuzhu-grok-4.7", "zhuzhu-hy4flash",
                      "hunyuan", "zhuzhu-mimo-v2.6-pro", "zhuzhu-step-5", "claude-sonnet", "gemini-3"):
            await hub.handle_command(cmd("cmd.settings.update", model=model))
            assert provider.api_surface == settings.api_surface == "chat"
        for model in ("openai/GPT-5", "zhuzhu-gpt-6.2-sol", "zhuzhu-gpt-6.1-terra", "o1", "o3-mini", "zhuzhu-o4-mini", "codex-mini-latest"):
            await hub.handle_command(cmd("cmd.settings.update", model=model))
            assert provider.api_surface == settings.api_surface == "responses"
        await hub.handle_command(cmd("cmd.settings.update", model="gpt-4.1", api_surface="chat"))
        assert provider.api_surface == settings.api_surface == "chat"
        await hub.handle_command(cmd("cmd.settings.update", refresh_models=True))
        probe.assert_awaited_once_with(broadcast=False)
    finally:
        await hub.close()


async def test_window_update_reaches_running_engine_and_projection(tmp_path: Path) -> None:
    harness = coding_harness(tmp_path, provider=ReplayProvider([ProviderResponse(text="done")]))
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    try:
        started = await hub.handle_command(cmd("cmd.run.start", prompt="test"))
        handle = hub.supervisor.get(started["run_id"])
        assert handle is not None
        context = hub.projection.snapshot.runs[handle.run_id].context
        context.last_real_input_tokens = 16000
        await hub.handle_command(cmd("cmd.policy.update", context_window_tokens=64000))
        assert handle.engine.budget.context_window_tokens == 64000
        assembler = handle.engine.context_assembler
        assert isinstance(assembler, CacheFirstContextAssembler)
        assert assembler.context_window_tokens == 64000
        assert context.context_window_tokens == 64000 and context.occupancy_pct == 25.0
        await handle.wait()
    finally:
        await hub.close()


async def test_thread_workspace_and_checkpoint_survive_repo_switch(tmp_path: Path) -> None:
    a, b = tmp_path / "repo-a", tmp_path / "repo-b"
    for path in (a, b):
        path.mkdir()
    database = tmp_path / "sessions.sqlite"

    def make_hub(root: Path, provider: ReplayProvider, store: SQLiteStore) -> ControlPlaneHub:
        hosts = HostRegistry([HostConfig(id="local", workspace=str(root))], discover_ssh_config=False)
        return ControlPlaneHub(harness=coding_harness(root, provider=provider, store=store), hosts=hosts)

    store = SQLiteStore(database)
    hub = make_hub(a, ReplayProvider([]), store)
    try:
        ta = (await hub.handle_command(cmd("cmd.thread.create")))["thread_id"]
        started = await hub.handle_command(cmd("cmd.run.start", thread_id=ta, prompt="A", read_only=True))
        rid = started["run_id"]
        run = hub.supervisor.get(rid)
        assert run is not None and run.state.metadata["read_only"] is True
        with pytest.raises(Exception, match="exhausted"):
            await run.wait()
        tb = (await hub.handle_command(cmd("cmd.thread.create")))["thread_id"]
        await hub.handle_command(cmd("cmd.host.configure", workspace=str(b)))
        await hub.handle_command(cmd("cmd.thread.select", thread_id=ta))
        assert hub.hosts.get_config("local").workspace == str(a)
        await hub.handle_command(cmd("cmd.thread.select", thread_id=tb))
        assert hub.hosts.get_config("local").workspace == str(b)
    finally:
        await hub.close()
        store.close()

    store = SQLiteStore(database)
    hub = make_hub(b, ReplayProvider([ProviderResponse(text="resumed A"), ProviderResponse(text="ran B")]), store)
    try:
        await hub.hydrate_from_store()
        snap = hub.projection.snapshot
        assert (snap.threads[ta].workspace, snap.threads[tb].workspace) == (str(a), str(b))
        await hub.handle_command(cmd("cmd.thread.select", thread_id=tb))
        await hub.handle_command(cmd("cmd.run.resume", run_id=rid))
        resumed = hub.supervisor.get(rid)
        assert resumed is not None and resumed.state.metadata["read_only"] is True
        assert (await resumed.wait()).final_text == "resumed A"
        assert hub.hosts.get_config("local").workspace == str(a)
        result = await hub.handle_command(cmd("cmd.run.start", thread_id=tb, prompt="B"))
        second = hub.supervisor.get(result["run_id"])
        assert second is not None and (await second.wait()).final_text == "ran B"
        assert snap.runs[second.run_id].workspace == str(b)
        assert hub.hosts.get_config("local").workspace == str(b)
    finally:
        await hub.close()
        store.close()


async def test_fork_and_pins_survive_hydration(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "continuity.sqlite3")
    harness = HarnessBuilder().with_store(store).with_provider(ReplayProvider([
        ProviderResponse(text="first result"), ProviderResponse(text="second result"),
    ])).build()
    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    first = await hub.handle_command(cmd("cmd.run.start", prompt="first", host_id="remote"))
    handle = hub.supervisor.get(first["run_id"])
    assert handle is not None
    await handle.wait()
    view = hub.projection.snapshot.runs[first["run_id"]]
    view.mission = MissionView(goal="finish project")
    await hub.handle_command(cmd("cmd.context.pin", run_id=first["run_id"], fact="verified evidence"))
    fork = await hub.handle_command(cmd("cmd.run.fork", run_id=first["run_id"]))
    await hub.close()

    hub = ControlPlaneHub(harness=harness, harness_factory=lambda _host, _workspace, _read_only: harness)
    try:
        await hub.hydrate_from_store()
        assert hub.projection.snapshot.runs[first["run_id"]].host_id == "remote"
        assert hub.projection.snapshot.threads[fork["thread_id"]].run_ids == [first["run_id"]]
        second = await hub.handle_command(cmd("cmd.run.start", prompt="continue", thread_id=fork["thread_id"]))
        continued = hub.supervisor.get(second["run_id"])
        assert continued is not None
        assert [m.plain_text() for m in continued.state.messages] == ["first", "first result", "continue"]
        assert continued.state.pack_data["mission"]["goal"] == "finish project"
        assert continued.state.pinned_facts == ["verified evidence"]
        await continued.wait()
        await hub.handle_command(cmd("cmd.thread.delete", thread_id=fork["thread_id"]))
        assert first["run_id"] in hub.projection.snapshot.runs
    finally:
        await hub.close()
        store.close()


async def test_model_rejection_requires_explicit_resume_and_persists_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = SQLiteStore(tmp_path / "recovery.sqlite3")
    requests: list[dict[str, Any]] = []
    patches: list[dict[str, Any]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        requests.append(body)
        if body["model"] == "before":
            return httpx.Response(400, json={"error": {"code": "content_policy", "message": "Request rejected"}})
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"resumed"}}]}\n\n')

    async def receive(message: dict[str, Any]) -> None:
        if message["type"] == "state.patch":
            patches.append(message["payload"])

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        provider = OpenAIProvider(base_url="https://mock.local/v1", model="before", api_surface="chat", client=client)
        harness = HarnessBuilder().with_store(store).with_provider(provider).build()
        hub = ControlPlaneHub(harness=harness)
        try:
            await hub.attach_client("test", receive)
            started = await hub.handle_command(cmd("cmd.run.start", prompt="original request"))
            rid = started["run_id"]
            handle = hub.supervisor.get(rid)
            assert handle is not None
            with pytest.raises(ProviderError, match="400.*Request rejected"):
                await handle.wait()
            view = hub.projection.snapshot.runs[rid]
            assert view.can_resume and view.model == "before" and view.status == "failed"
            assert "Request rejected" in (view.error or "")
            assert patches[-1]["event"]["payload"]["can_resume"] is True
            assert len(requests) == 1

            await hub.handle_command(cmd("cmd.settings.update", model="after", api_surface="chat"))
            assert view.model == "before" and len(requests) == 1
            await hub.handle_command(cmd("cmd.run.resume", run_id=rid))
            resumed = hub.supervisor.get(rid)
            assert resumed is not None and (await resumed.wait()).final_text == "resumed"
            assert [body["model"] for body in requests] == ["before", "after"]
            assert requests[0]["messages"][0] == requests[1]["messages"][0]
            assert view.model == "after" and not view.can_resume
            assert [patch["summary"]["model"] for patch in patches
                    if patch["event"]["kind"] == "run.started"] == ["before", "after"]
            await hub.handle_command(cmd("cmd.settings.update", model="future", api_surface="chat"))
        finally:
            await hub.close()

        fresh = ControlPlaneHub(harness=harness)
        try:
            monkeypatch.setattr(fresh, "_probe_provider", AsyncMock())
            await fresh.hydrate_from_store()
            assert fresh.projection.snapshot.settings.provider.model == "future"
            assert fresh.projection.snapshot.runs[rid].model == "after"
        finally:
            await fresh.close()
            store.close()


async def test_restart_and_rewind_keep_different_context_boundaries(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "rewind.sqlite3")
    executed: list[str] = []

    @tool(name="observe")
    async def observe(label: str) -> str:
        executed.append(label)
        return f"observation: {label}"

    @tool(name="fail_after_tool_started")
    async def fail_after_tool_started() -> str:
        raise RunCancelledError("aborted during tool execution")

    harness = (HarnessBuilder().with_store(store).with_tool(observe).with_tool(fail_after_tool_started)
               .with_provider(ReplayProvider([
                   ProviderResponse(text="previous answer"),
                   ProviderResponse(text="completed first turn", tool_calls=(ToolCall("one", "observe", {"label": "keep"}),)),
                   ProviderResponse(text="partial second turn", tool_calls=(
                       ToolCall("two", "observe", {"label": "discard"}), ToolCall("three", "fail_after_tool_started"),
                   )),
                   ProviderResponse(text="restarted"), ProviderResponse(text="continued fork"),
               ])).build())
    hub = ControlPlaneHub(harness=harness)

    async def start(prompt: str, **kwargs: object) -> RunHandle:
        result = await hub.handle_command(cmd("cmd.run.start", prompt=prompt, **kwargs))
        handle = hub.supervisor.get(result["run_id"])
        assert handle is not None
        return handle

    try:
        previous = await start("previous request")
        await previous.wait()
        failed = await start("original request")
        assert (await failed.wait()).status == "cancelled"
        view = hub.projection.snapshot.runs[failed.run_id]
        assert view.turn == 2 and not view.can_resume
        assert view.timeline[-1].text == "observation: discard"
        with pytest.raises(ValueError, match="cannot safely resume"):
            await hub.handle_command(cmd("cmd.run.resume", run_id=failed.run_id))

        restart = await start("original request")
        assert [m.plain_text() for m in restart.state.messages] == ["previous request", "previous answer", "original request"]
        await restart.wait()

        fork = await hub.handle_command(cmd("cmd.run.fork", run_id=failed.run_id, at_turn=1))
        snapshot = hub.projection.snapshot
        assert snapshot.active_thread_id == fork["thread_id"]
        assert snapshot.threads[fork["thread_id"]].run_ids == [previous.run_id]
        assert snapshot.threads[view.thread_id].run_ids == [previous.run_id, failed.run_id, restart.run_id]
        assert executed == ["keep", "discard"]
        await hub.close()
        hub = ControlPlaneHub(harness=harness)
        await hub.hydrate_from_store()
        assert not hub.projection.snapshot.runs[failed.run_id].can_resume
        continued = await start("continue", thread_id=fork["thread_id"])
        assert [m.plain_text() for m in continued.state.messages] == [
            "previous request", "previous answer", "original request", "completed first turn",
            "[observe] observation: keep", "continue",
        ]
        await continued.wait()
        assert executed == ["keep", "discard"]
    finally:
        await hub.close()
        store.close()


async def test_reload_drains_through_durable_finish(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "reload.sqlite3")
    requested = asyncio.Event()
    proceed = asyncio.Event()
    reloaded = asyncio.Event()

    @tool(name="ask_reload")
    async def ask_reload() -> str:
        await hub.request_supervised_reload("test")
        requested.set()
        await proceed.wait()
        return "reload queued"

    harness = HarnessBuilder().with_store(store).with_tool(ask_reload).with_provider(ReplayProvider([
        ProviderResponse(tool_calls=(ToolCall("reload", "ask_reload"),)),
        ProviderResponse(text="complete summary"),
    ])).build()
    hub = ControlPlaneHub(
        harness=harness,
        harness_factory=lambda _host, _workspace, _read_only: harness,
        reload_grace_seconds=0.05,
    )
    hub.set_reload_trigger(reloaded.set)
    try:
        started = await hub.handle_command(cmd("cmd.run.start", prompt="upgrade"))
        await asyncio.wait_for(requested.wait(), timeout=3)
        await asyncio.sleep(0.08)
        assert not reloaded.is_set()
        proceed.set()
        await asyncio.wait_for(reloaded.wait(), timeout=3)
        summary = await store.get_run_summary(started["run_id"])
        assert summary is not None and summary["final_text"] == "complete summary"
        assert (await store.list_events(started["run_id"]))[-1].kind == EventKind.RUN_FINISHED
    finally:
        proceed.set()
        await hub.close()
        store.close()


async def test_human_respond_resumes_need_human_run_after_hub_restart(tmp_path: Path) -> None:
    from nanotask.core import BaseHook, HookDecision, RunState

    class PauseOnceHook(BaseHook):
        name = "pause_once"

        def __init__(self) -> None:
            self.paused = False

        async def before_tool(self, state: RunState, call: ToolCall) -> HookDecision:
            if not self.paused:
                self.paused = True
                state.pack_data["guardrails"] = {"error_streak": 5, "repeat_count": 4, "last_error_turn": 1}
                return HookDecision.need_human("needs operator")
            return HookDecision.allow()

    @tool(name="noop")
    async def noop() -> str:
        return "ok"

    store = SQLiteStore(tmp_path / "human_restart.sqlite3")
    hook = PauseOnceHook()
    h1 = (
        HarnessBuilder()
        .with_store(store)
        .with_tool(noop)
        .with_hook(hook)
        .with_provider(ReplayProvider([ProviderResponse(tool_calls=(ToolCall("c1", "noop"),))]))
        .build()
    )
    hub1 = ControlPlaneHub(harness=h1, harness_factory=lambda _h, _w, _r: h1)
    try:
        started = await hub1.handle_command(cmd("cmd.run.start", prompt="do work"))
        rid = str(started["run_id"])
        handle1 = hub1.supervisor.get(rid)
        assert handle1 is not None
        res1 = await handle1.wait()
        assert res1.status.value == "need_human"
    finally:
        await hub1.close()

    h2 = (
        HarnessBuilder()
        .with_store(store)
        .with_tool(noop)
        .with_hook(hook)
        .with_provider(ReplayProvider([ProviderResponse(text="resumed after restart")]))
        .build()
    )
    hub2 = ControlPlaneHub(harness=h2, harness_factory=lambda _h, _w, _r: h2)
    try:
        await hub2.hydrate_from_store()
        assert hub2.supervisor.get(rid) is None
        assert hub2.projection.snapshot.runs[rid].status == "need_human"
        await hub2.handle_command(cmd("cmd.human.respond", run_id=rid, text="Continue"))
        handle2 = hub2.supervisor.get(rid)
        assert handle2 is not None
        res2 = await handle2.wait()
        assert res2.status.value == "completed"
        assert res2.final_text == "resumed after restart"
        assert handle2.state.pack_data["guardrails"]["error_streak"] == 0
    finally:
        await hub2.close()
        store.close()


@pytest.mark.asyncio
async def test_interrupted_run_recovers_turn_final_text_and_thread_history(tmp_path: Path) -> None:
    from nanotask.core.checkpoint import snapshot_run
    from nanotask.core.events import EventKind
    from nanotask.core.types import Checkpoint, RunState, RunStatus

    store = SQLiteStore(tmp_path / "interrupted.sqlite3")
    await store.upsert_workspace("local:.", name=".", root_path=".", host_id="local")
    await store.upsert_thread("t_int", workspace_id="local:.", title="Interrupted")
    state = RunState(run_id="run_int_1", thread_id="t_int", status=RunStatus.RUNNING, turn=0)
    await store.save_run_summary(state)
    state.turn = 4
    await store.append_event("run_int_1", EventKind.TURN_STARTED, {"turn": 4})
    await store.save_checkpoint(
        Checkpoint(
            run_id="run_int_1",
            turn=4,
            event_seq=1,
            status=RunStatus.RUNNING,
            state_snapshot=snapshot_run(state),
        )
    )
    await store.append_event("run_int_1", EventKind.USER_MESSAGE, {"turn": 0, "text": "audit everything"})
    await store.append_event(
        "run_int_1",
        EventKind.MODEL_COMPLETED,
        {"turn": 4, "finish_reason": "stop", "text": "Audit complete before reboot.", "usage": {}},
    )

    changed = await store.mark_active_runs_interrupted()
    assert changed == 1
    row = await store.get_run_summary("run_int_1")
    assert row is not None
    assert row["status"] == "interrupted"
    assert row["turn"] == 4
    assert row["final_text"] == "Audit complete before reboot."

    h2 = (
        HarnessBuilder()
        .with_store(store)
        .with_provider(ReplayProvider([ProviderResponse(text="continued")]))
        .build()
    )
    hub2 = ControlPlaneHub(harness=h2, harness_factory=lambda _h, _w, _r: h2)
    try:
        await hub2.hydrate_from_store()
        view = hub2.projection.snapshot.runs["run_int_1"]
        assert view.turn == 4
        assert view.final_text == "Audit complete before reboot."
        from nanotask.server.thread_ops import collect_thread_context

        msgs, _, _ = collect_thread_context(hub2.projection.snapshot, hub2._fork_contexts, "t_int")
        assert any("Audit complete before reboot." in m.plain_text() for m in msgs)
    finally:
        await hub2.close()
        store.close()
