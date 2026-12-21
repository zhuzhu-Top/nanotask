import json

from aiohttp.test_utils import TestClient, TestServer

from nanotask.app import HarnessBuilder
from nanotask.core import EventKind, ReplayProvider, RunEvent
from nanotask.server import ControlPlaneHub, create_web_app


async def test_ws_wire_budget_and_ordered_detail_after_reconnect() -> None:
    hub = ControlPlaneHub(harness=HarnessBuilder().with_provider(ReplayProvider([])).build())
    projection = hub.projection
    output = "unique-tool-result:" + "x" * 32_000
    for index in range(30):
        rid = f"r{index}"
        projection.register_run(rid, f"t{index // 10}", system_prompt="system-rules" * 5_000)
        for seq in range(1, 21):
            projection.apply_event(RunEvent(rid, seq, EventKind.TOOL_COMPLETED, {
                "call_id": f"c{seq}", "tool": "read", "output": output,
            }))
    assert len(projection.snapshot.model_dump_json().encode()) > 20_000_000
    app, _ = create_web_app(hub)
    async with TestClient(TestServer(app)) as client:
        auth = await client.get("/api/session")
        assert auth.status == 204 and await auth.read() == b""
        async with client.ws_connect("/ws") as ws, client.ws_connect("/ws") as observer:
            raw = (await ws.receive(timeout=2)).data
            assert len(raw.encode()) < 16_384
            snap = json.loads(raw)
            assert snap["type"] == "state.snapshot"
            assert len(snap["payload"]["runs"]) == 30
            assert snap["payload"]["runs"]["r0"]["tool_call_count"] == 20
            assert "unique-tool-result:" not in raw and "system-rules" not in raw
            assert (await observer.receive_json(timeout=2))["type"] == "state.snapshot"

            await ws.send_json({"type": "cmd.run.detail", "payload": {"run_id": "r0"}})
            raw_detail = (await ws.receive(timeout=2)).data
            detail = json.loads(raw_detail)
            assert detail["type"] == "state.run_detail"
            assert detail["payload"]["run"]["run_id"] == "r0"
            assert raw_detail.count("unique-tool-result:") == 20
            assert "output" not in detail["payload"]["run"]["timeline"][0]
            for seq in range(21, 53):
                await hub.harness.event_bus.publish(RunEvent("r0", seq, EventKind.MODEL_DELTA, {"text": "ab"}))
            traffic = 0
            for _ in range(32):
                raw_patch = (await ws.receive(timeout=2)).data
                traffic += len(raw_patch.encode())
                patch = json.loads(raw_patch)
                assert patch["type"] == "state.patch"
                assert set(patch["payload"]) == {"seq", "run_id", "event"}
            assert traffic < 12_000
            assert (await observer.receive_json(timeout=2))["type"] == "state.patch"
            await hub.handle_command({"type": "cmd.thread.rename", "payload": {"thread_id": "t0", "title": "renamed"}})

        async with client.ws_connect("/ws") as reconnected:
            snap = await reconnected.receive_json(timeout=2)
            assert snap["payload"]["threads"]["t0"]["title"] == "renamed"
            await reconnected.send_json({"type": "cmd.run.detail", "payload": {"run_id": "r0"}})
            detail = await reconnected.receive_json(timeout=2)
            assert detail["seq"] == snap["seq"]
            assert detail["payload"]["run"]["streaming_text"] == "ab" * 32
