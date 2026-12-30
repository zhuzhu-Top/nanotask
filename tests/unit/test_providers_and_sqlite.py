"""Unit tests for Phase 2: zero-mixin OpenAI/Anthropic providers, stall watchdog, and 6-table SQLiteStore."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

import httpx
import pytest

from nanotask.core import (
    EventKind,
    ImagePart,
    Message,
    ProviderError,
    ProviderResponse,
    ReplayProvider,
    RunEngine,
    RunState,
    RunStatus,
    TextPart,
    ToolRegistry,
    ToolSpec,
)
from nanotask.providers import (
    AnthropicProvider,
    HTTPTransport,
    OpenAIProvider,
    ProviderAuthError,
    ProviderStallError,
    lookup_model_limits,
)
from nanotask.storage import OptimisticLockError, SQLiteStore


class _AsyncBytesStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], *, delay: float = 0.0) -> None:
        self._chunks = chunks
        self._delay = delay

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            if self._delay > 0:
                await asyncio.sleep(self._delay)
            yield chunk


async def test_openai_responses_streaming_multimodal_and_usage(tmp_path: Path) -> None:
    png = tmp_path / "screen.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    captured_body: dict[str, object] = {}

    sse_lines = [
        b'data: {"type":"response.output_text.delta","delta":"Hello "}\n\n',
        b'data: {"type":"response.output_text.delta","delta":"world"}\n\n',
        b'data: {"type":"response.output_item.added","item":{"type":"function_call","id":"fc_1","call_id":"call_1","name":"tap","arguments":""}}\n\n',
        b'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","delta":"{\\"x\\": 42}"}\n\n',
        b'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":500,"output_tokens":30,"input_tokens_details":{"cached_tokens":400}}}}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/responses")
        captured_body.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(
        base_url="https://mock.local/v1",
        model="gpt-5.6-sol",
        api_key="sk-test-secret-123456",
        api_surface="responses",
        client=client,
    )
    deltas: list[str] = []
    msg = Message.user("see screen", parts=(ImagePart(path=str(png)),))
    spec = ToolSpec(name="tap", description="tap", parameters={"type": "object", "properties": {"x": {"type": "integer"}}})

    resp = await provider.complete(
        "sys prompt",
        [msg],
        [spec],
        ephemeral_tail=["[Meter: 10%]"],
        on_delta=lambda d: deltas.append(d),
    )
    await client.aclose()

    assert resp.text == "Hello world"
    assert "".join(deltas) == "Hello world"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_1"
    assert resp.tool_calls[0].arguments == {"x": 42}
    assert resp.usage.input_tokens == 500
    assert resp.usage.cached_tokens == 400
    assert "instructions" not in captured_body
    raw_input = captured_body["input"]
    assert isinstance(raw_input, list)
    assert raw_input[0] == {"type": "message", "role": "developer", "content": "sys prompt"}
    assert [item.get("role") for item in raw_input] == ["developer", "user"]
    assert raw_input[1]["content"][-1]["text"] == "[Meter: 10%]"
    assert any(
        isinstance(c, dict) and c.get("type") == "input_image"
        for item in raw_input
        if isinstance(item, dict) and isinstance(item.get("content"), list)
        for c in item["content"]
    )


@pytest.mark.parametrize(("error_type", "code", "message", "retry"), [
    ("upstream_error", 11133, "The model cannot handle this request. Please retry", True),
    ("upstream_error", None, "Service temporarily unavailable", True),
    ("upstream_error", None, "Unknown upstream error", False),
    ("invalid_request_error", None, "Please retry", False),
    ("upstream_error", "context_length_exceeded", "Please retry", False),
    ("upstream_error", "model_not_found", "Please retry", False),
    ("upstream_error", "content_policy", "Please retry", False),
])
async def test_http_400_retry_is_selective_and_bounded(
    error_type: str, code: int | str | None, message: str, retry: bool,
) -> None:
    attempts = 0
    retries = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        assert request.url.path == "/responses"
        return httpx.Response(400, json={"error": {"type": error_type, "code": code, "message": message}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        transport = HTTPTransport(base_url="https://mock.local", headers={}, max_retries=2, backoff_base=0, client=client)
        with pytest.raises(ProviderError) as caught:
            async for _ in transport.stream_sse("/responses", {}, on_retry=lambda: retries.append(attempts)):
                pytest.fail("unexpected SSE response")
    assert caught.value.retryable is retry
    assert retries == ([1, 2] if retry else [])
    assert attempts == (3 if retry else 1)


@pytest.mark.parametrize("status", [400, 401, 404, 405, 501])
async def test_responses_errors_do_not_switch_api_surface(status: int) -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(status, json={"error": {"message": "unavailable"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAIProvider(base_url="https://mock.local/v1", api_surface="responses", client=client)
        with pytest.raises(ProviderError, match=str(status)):
            await provider.complete("workspace rules", [], [])
        assert provider.api_surface == "responses" and paths == ["/v1/responses"]


@pytest.mark.parametrize(("surface", "event", "error"), [
    ("chat", {"choices": [{"finish_reason": "content_filter"}]}, "content_filter"),
    ("responses", {"type": "response.refusal.done", "refusal": "Request refused"}, "Request refused"),
    ("responses", {"type": "response.incomplete", "response": {
        "incomplete_details": {"reason": "content_filter"},
    }}, "content_filter"),
    ("responses", {"type": "response.failed", "response": {
        "error": {"message": "Rejected by upstream"},
    }}, "Rejected by upstream"),
])
async def test_streamed_policy_rejection_is_an_error(
    surface: Literal["chat", "responses"], event: dict[str, object], error: str,
) -> None:
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, text=f"data: {json.dumps(event)}\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAIProvider(base_url="https://mock.local/v1", api_surface=surface, client=client)
        with pytest.raises(ProviderError, match=error):
            await provider.complete("workspace rules", [], [])
        assert provider.api_surface == surface
        assert paths == ["/v1/responses" if surface == "responses" else "/v1/chat/completions"]


async def test_openai_chat_completions_streaming() -> None:
    sse_lines = [
        b'data: {"choices":[{"delta":{"content":"Hi!"}}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"tc1","function":{"name":"read","arguments":"{\\"path\\":"}}]}}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\\"a.py\\"}"}}]}}]}\n\n',
        b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":200,"completion_tokens":25,"prompt_tokens_details":{"cached_tokens":150}}}\n\n',
        b"data: [DONE]\n\n",
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = OpenAIProvider(
        base_url="https://mock.local/v1",
        model="gpt-5.6-sol",
        api_surface="chat",
        client=client,
    )
    resp = await provider.complete("sys", [Message.user("read a.py")], [])
    await client.aclose()

    assert resp.text == "Hi!"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "read"
    assert resp.tool_calls[0].arguments == {"path": "a.py"}
    assert resp.usage.cached_tokens == 150


async def test_anthropic_streaming_with_prompt_caching() -> None:
    captured: dict[str, object] = {}
    sse_lines = [
        b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":50,"cache_read_input_tokens":300}}}\n\n',
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Working"}}\n\n',
        b'event: content_block_start\ndata: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"tu_1","name":"ls"}}\n\n',
        b'event: content_block_delta\ndata: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"path\\":\\".\\"}"}}\n\n',
        b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"tool_use"},"usage":{"output_tokens":40}}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AnthropicProvider(
        api_key="sk-ant-test-99999",
        base_url="https://mock.anthropic/v1",
        client=client,
    )
    resp = await provider.complete("static sys", [Message.user("go")], [])
    await client.aclose()

    assert resp.text == "Working"
    assert resp.tool_calls[0].name == "ls"
    assert resp.tool_calls[0].arguments == {"path": "."}
    assert resp.usage.cached_tokens == 300
    assert resp.usage.input_tokens == 350
    sys_blocks = captured["system"]
    assert isinstance(sys_blocks, list)
    assert sys_blocks[0]["cache_control"] == {"type": "ephemeral"}


async def test_stall_watchdog_ignores_keepalive_comments_and_redacts_auth_error() -> None:
    # 1. Real wire SSE keepalives (`: keepalive\n\n` with trailing blank line) must STILL trigger ProviderStallError!
    keepalives = [b": keepalive\n\n" for _ in range(10)]

    def stalled_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_AsyncBytesStream(keepalives, delay=0.04))

    client = httpx.AsyncClient(transport=httpx.MockTransport(stalled_handler))
    provider = OpenAIProvider(
        base_url="https://mock.local/v1",
        api_surface="responses",
        stall_timeout=0.14,
        max_retries=0,
        client=client,
    )
    with pytest.raises(ProviderStallError):
        await provider.complete("sys", [Message(role="user", parts=(TextPart("hi"),))], [])
    await client.aclose()

    # 1b. Incomplete chunked read mid-reasoning (before any visible output_text delta) must retry cleanly!
    attempts = 0

    class _DroppingReasoningStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'event: response.created\ndata: {"type":"response.created"}\n\n'
            yield b'event: response.reasoning_summary_text.delta\ndata: {"type":"response.reasoning_summary_text.delta","delta":"stale_thought_"}\n\n'
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body (incomplete chunked read)")

    def flaky_reasoning_handler(_: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(200, stream=_DroppingReasoningStream())
        return httpx.Response(
            200,
            stream=_AsyncBytesStream([
                b'event: response.reasoning_summary_text.delta\ndata: {"type":"response.reasoning_summary_text.delta","delta":"clean_thought"}\n\n',
                b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"Recovered answer"}\n\n',
                b'event: response.completed\ndata: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":10,"output_tokens":5}}}\n\n',
            ]),
        )

    client_retry = httpx.AsyncClient(transport=httpx.MockTransport(flaky_reasoning_handler))
    provider_retry = OpenAIProvider(
        base_url="https://mock.local/v1",
        api_surface="responses",
        max_retries=2,
        client=client_retry,
    )
    provider_retry.transport.backoff_base = 0.01
    recovered = await provider_retry.complete("sys", [Message.user("hi")], [])
    await client_retry.aclose()
    assert attempts == 2
    assert recovered.text == "Recovered answer"
    assert recovered.metadata["reasoning_summary"] == "clean_thought"

    # 2. 401 fails fast without retry and redacts api_key
    calls = 0

    def auth_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, text="invalid key sk-ultra-secret-token")

    client2 = httpx.AsyncClient(transport=httpx.MockTransport(auth_handler))
    provider2 = OpenAIProvider(
        base_url="https://mock.local/v1",
        api_key="sk-ultra-secret-token",
        max_retries=3,
        client=client2,
    )
    with pytest.raises(ProviderAuthError) as exc_info:
        await provider2.complete("sys", [Message.user("hi")], [])
    await client2.aclose()
    assert calls == 1
    assert "sk-ultra-secret-token" not in str(exc_info.value)

    # 3. Model limits lookup
    assert lookup_model_limits("gpt-5.6-sol").context_window == 400_000
    assert lookup_model_limits("custom-model", overrides={"custom-model": 64_000}).context_window == 64_000


async def test_codebuddy_proxy_responses_output_item_done_cache_key_and_failed_stream() -> None:
    captured: dict[str, object] = {}
    sse_lines = [
        b'data: {"type":"response.reasoning_summary_text.delta","delta":"thinking..."}\n\n',
        b'data: {"type":"response.output_item.done","item":{"type":"function_call","id":"fc_done","call_id":"call_done","name":"read","arguments":"{\\"path\\":\\"README.md\\"}"}}\n\n',
        b'data: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":300,"output_tokens":20,"prompt_cache_hit_tokens":250}}}\n\n',
    ]

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, stream=_AsyncBytesStream(sse_lines))

    client = httpx.AsyncClient(transport=httpx.MockTransport(ok_handler))
    provider = OpenAIProvider(
        base_url="http://127.0.0.1:8765/v1",
        model="gpt-5.6-sol",
        api_surface="responses",
        reasoning_effort="off",
        client=client,
    )
    resp = await provider.complete("sys", [Message.user("read readme")], [], cache_key="thread_cb_1")
    await client.aclose()

    assert captured["prompt_cache_key"] == "thread_cb_1"
    assert captured["reasoning"] == {"effort": "none"}
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].id == "call_done"
    assert resp.tool_calls[0].arguments == {"path": "README.md"}
    assert resp.usage.cached_tokens == 250
    assert resp.metadata["reasoning_summary"] == "thinking..."

    # response.failed must raise ProviderError instead of silently succeeding
    fail_lines = [b'data: {"type":"response.failed","error":{"message":"upstream failed"}}\n\n']
    client2 = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=_AsyncBytesStream(fail_lines))))
    provider2 = OpenAIProvider(base_url="http://127.0.0.1:8765/v1", max_retries=0, client=client2)
    with pytest.raises(RuntimeError, match="upstream failed"):
        await provider2.complete("sys", [Message.user("hi")], [])
    await client2.aclose()


async def test_sqlite_store_six_tables_durability_and_maintenance(tmp_path: Path) -> None:
    db = SQLiteStore(tmp_path / "nanotask_v2.sqlite3")
    try:
        await db.upsert_workspace("ws_1", name="Remote Linux", root_path="/home/dev/app", host_id="ssh://gpu-box")
        await db.upsert_thread("th_1", workspace_id="ws_1", title="Fix build")

        workspaces = await db.list_workspaces()
        assert len(workspaces) == 1
        assert workspaces[0]["host_id"] == "ssh://gpu-box"

        threads = await db.list_threads("ws_1")
        assert len(threads) == 1 and threads[0]["title"] == "Fix build"

        # Drive a real RunEngine against SQLiteStore
        provider = ReplayProvider([ProviderResponse(text="all done!")], stream_chunk_size=3)
        engine = RunEngine(provider=provider, tools=ToolRegistry(), store=db)
        state = RunState(run_id="run_sql_1", thread_id="th_1", messages=[Message.user("hello")])
        res = await engine.run(state)
        assert res.status == RunStatus.COMPLETED

        events = await db.list_events("run_sql_1")
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
        assert any(e.kind == EventKind.MODEL_DELTA for e in events)

        cp = await db.load_latest_checkpoint("run_sql_1")
        assert cp is not None and cp.turn == 1

        # Crash recovery: neither an executing child nor a waiter survives restart.
        for status in (RunStatus.RUNNING, RunStatus.QUEUED):
            await db.save_run_summary(RunState(run_id=status.value, thread_id="th_1", status=status))
        marked = await db.mark_active_runs_interrupted()
        assert marked == 2
        for run_id in ("running", "queued"):
            summary = await db.get_run_summary(run_id)
            assert summary is not None and summary["status"] == "interrupted"

        # Optimistic locked pack_state
        v1 = await db.set_pack_state("run", "run_sql_1", "context", "pins", {"facts": ["f1"]}, expected_version=0)
        assert v1 == 1
        with pytest.raises(OptimisticLockError):
            await db.set_pack_state("run", "run_sql_1", "context", "pins", {"facts": []}, expected_version=0)

        # Maintenance: checkpoint retention + prune deltas + stats + checkpoint + vacuum
        from nanotask.core import Checkpoint

        for t in range(1, 9):
            await db.save_checkpoint(Checkpoint("run_active", t, t, RunStatus.RUNNING, {"turn": t}, {}))
        # Active run retains at most max_active_checkpoints (default 5)
        active_cnt = db._conn.execute("SELECT COUNT(*) FROM checkpoints WHERE run_id='run_active'").fetchone()[0]
        assert active_cnt == 5
        assert (await db.load_latest_checkpoint("run_active")).turn == 8  # type: ignore[union-attr]

        # Terminal save_run_summary automatically compacts that run's checkpoints to latest 1
        await db.save_run_summary(RunState(run_id="run_active", thread_id="th_1", status=RunStatus.COMPLETED, turn=8))
        done_cnt = db._conn.execute("SELECT COUNT(*) FROM checkpoints WHERE run_id='run_active'").fetchone()[0]
        assert done_cnt == 1
        assert (await db.load_latest_checkpoint("run_active")).turn == 8  # type: ignore[union-attr]

        # Explicit prune_old_checkpoints cleans legacy multi-row finished runs
        for t in range(1, 4):
            db._conn.execute(
                "INSERT INTO checkpoints VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("run_sql_1", t + 10, t + 10, "completed", "{}", "{}", "2026-01-01T00:00:00Z"),
            )
        db._conn.commit()
        pruned_cps = await db.prune_old_checkpoints(keep_per_run=1)
        assert pruned_cps == 3

        pruned = await db.prune_stream_deltas()
        assert pruned >= 3
        stats = await db.stats()
        assert stats["workspaces"] == 1 and stats["runs"] == 4 and stats["pack_state"] == 1
        await db.wal_checkpoint()
        await db.vacuum()
    finally:
        db.close()


async def test_invalid_json_tool_arguments_return_clean_error_instead_of_type_error() -> None:
    from nanotask.core import CancellationToken, ToolContext, tool

    @tool(name="demo_tool")
    def demo_tool(x: int) -> str:
        return str(x)

    state = RunState()
    ctx = ToolContext(state.run_id, 1, "c_bad", CancellationToken(), state)
    res = await demo_tool.execute({"_raw_invalid_json": '{"x": '}, ctx)
    assert res.is_error
    assert "Invalid JSON" in res.plain_text()
    assert "unexpected keyword argument" not in res.plain_text()


async def test_openai_responses_replays_reasoning_items_and_supports_max_effort() -> None:
    """Multi-turn Responses API preserves raw reasoning items (incl. encrypted_content) across turns & checkpoints."""
    from typing import Any

    from nanotask.core import Checkpoint, tool
    from nanotask.core.checkpoint import restore_run, snapshot_run
    from nanotask.storage import InMemoryStore

    requests: list[dict[str, Any]] = []
    reasoning_item = {
        "id": "rs_01",
        "type": "reasoning",
        "summary": [{"type": "summary_text", "text": "thinking step"}],
        "encrypted_content": "enc_blob_abc123",
        "status": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        requests.append(body)
        if len(requests) == 1:
            chunks = [
                f'event: response.output_item.done\ndata: {json.dumps({"type": "response.output_item.done", "item": reasoning_item})}\n\n'.encode(),
                f'event: response.output_item.done\ndata: {json.dumps({"type": "response.output_item.done", "item": {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "ping", "arguments": "{}"}})}\n\n'.encode(),
                f'event: response.completed\ndata: {json.dumps({"type": "response.completed", "response": {"status": "completed", "output": [reasoning_item], "usage": {"input_tokens": 10, "output_tokens": 5}}})}\n\n'.encode(),
            ]
            return httpx.Response(200, stream=_AsyncBytesStream(chunks))
        chunks = [
            b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"done"}\n\n',
            b'event: response.completed\ndata: {"type":"response.completed","response":{"status":"completed","usage":{"input_tokens":20,"output_tokens":4}}}\n\n',
        ]
        return httpx.Response(200, stream=_AsyncBytesStream(chunks))

    @tool(name="ping")
    def ping() -> str:
        return "pong"

    tools = ToolRegistry()
    tools.register(ping)
    store = InMemoryStore()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAIProvider(
            base_url="https://api.minimax.cn/v1",
            model="MiniMax-Internal-Model",
            api_key="mm-key",
            api_surface="responses",
            reasoning_effort="max",
            client=client,
        )
        engine = RunEngine(provider=provider, tools=tools, store=store)
        state = RunState(run_id="r_mm", thread_id="t_mm", system_prompt="sys", messages=[Message.user("hi")])
        res = await engine.run(state)

    assert res.status == RunStatus.COMPLETED and res.final_text == "done"
    assert len(requests) == 2
    assert requests[0]["reasoning"] == {"effort": "max", "summary": "detailed"}
    # Turn 2 input MUST replay the exact reasoning item (None stripped) before function_call & function_call_output
    second_input = requests[1]["input"]
    replayed = [item for item in second_input if item.get("type") == "reasoning"]
    assert replayed == [{
        "id": "rs_01",
        "type": "reasoning",
        "summary": [{"type": "summary_text", "text": "thinking step"}],
        "encrypted_content": "enc_blob_abc123",
    }]
    types_after_user = [item.get("type") for item in second_input[2:]]
    assert types_after_user[:3] == ["reasoning", "function_call", "function_call_output"]

    # Checkpoint round-trip preserves responses_reasoning_items
    snap = snapshot_run(state)
    restored = restore_run(Checkpoint("r_mm", state.turn, state.last_event_seq, state.status, snap, {}))
    assistant_msgs = [m for m in restored.messages if m.role == "assistant"]
    assert assistant_msgs[0].metadata["responses_reasoning_items"] == replayed


async def test_sqlite_wal_reader_pool_and_monotonic_seq_cache(tmp_path: Path) -> None:
    """File-backed SQLiteStore serves reads from query_only WAL readers without blocking on writer lock."""
    import asyncio

    db = SQLiteStore(tmp_path / "wal_test.db", reader_pool_size=2)
    try:
        assert len(db._read_conns) == 2
        # Write events and verify monotonic seq cache
        ev1 = await db.append_event("run_seq", EventKind.RUN_STARTED, {"n": 1})
        ev2 = await db.append_event("run_seq", EventKind.MODEL_DELTA, {"n": 2})
        assert (ev1.seq, ev2.seq) == (1, 2)
        assert db._run_seqs["run_seq"] == 2

        # Hold the writer lock on the current thread and verify concurrent reads still complete via reader pool
        with db._lock:
            events = await asyncio.wait_for(db.list_events("run_seq"), timeout=2.0)
            assert [e.seq for e in events] == [1, 2]

        # Deleting run clears seq cache and allows clean reuse
        await db.delete_runs(["run_seq"])
        assert "run_seq" not in db._run_seqs
        ev_new = await db.append_event("run_seq", EventKind.RUN_STARTED, {"n": 1})
        assert ev_new.seq == 1
    finally:
        db.close()
