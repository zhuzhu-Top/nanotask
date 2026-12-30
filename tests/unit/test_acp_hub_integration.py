"""Integration tests for AcpRunDriver + ControlPlaneHub + UIProjection + SQLiteStore."""

from __future__ import annotations

import asyncio
import sys
import textwrap
from pathlib import Path

import pytest

from nanotask.acp import AcpAgentProfile, register_acp_profile
from nanotask.acp.dialect import BUILTIN_PROFILES
from nanotask.app import HostRegistry, acp_harness
from nanotask.server import ControlPlaneHub
from nanotask.storage import SQLiteStore

HUB_MOCK_ACP_PY = textwrap.dedent("""
import json
import sys

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if method == "initialize":
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "id": req_id,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Hub Mock ACP", "version": "2.0.0"},
                "agentCapabilities": {"loadSession": True, "sessionCapabilities": {"list": {}, "resume": {}}},
            },
        }) + "\\n")
        sys.stdout.flush()
    elif method == "session/new":
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "id": req_id,
            "result": {
                "sessionId": "acp_sess_1",
                "models": {"currentModelId": "acp-model-a", "availableModels": [{"modelId": "acp-model-a"}, {"modelId": "acp-model-b"}]},
                "configOptions": [{"id": "effort", "category": "reasoning_effort", "currentValue": "medium", "options": [{"value": "low"}, {"value": "high"}]}],
            },
        }) + "\\n")
        sys.stdout.flush()
    elif method == "session/load":
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "id": req_id,
            "result": {"sessionId": params["sessionId"]},
        }) + "\\n")
        sys.stdout.flush()
    elif method in {"session/set_model", "session/set_config_option"}:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {}}) + "\\n")
        sys.stdout.flush()
    elif method == "session/prompt":
        sid = params["sessionId"]
        prompt_txt = "".join(b.get("text", "") for b in params.get("prompt", []) if b.get("type") == "text")
        if "turn2_check" in prompt_txt:
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "method": "session/update",
                "params": {"sessionId": sid, "update": {"sessionUpdate": "usage_update", "size": 512000, "used": 400000}},
            }) + "\\n")
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "method": "session/update",
                "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "tool_call", "toolCallId": "steps_1", "kind": "other",
                    "title": "Run update_steps", "status": "completed",
                    "rawInput": {"steps": [
                        {"status": "done", "title": "Step A"},
                        {"status": "in_progress", "title": "Step B"},
                        {"status": "pending", "title": "Step C"},
                    ]},
                }},
            }) + "\\n")
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "method": "session/update",
                "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Reused {sid}"}}},
            }) + "\\n")
            sys.stdout.write(json.dumps({
                "jsonrpc": "2.0", "id": req_id,
                "result": {"stopReason": "end_turn", "usage": {"inputTokens": 35000, "outputTokens": 20000, "cachedReadTokens": 2700000}},
            }) + "\\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "method": "session/update",
            "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call", "toolCallId": "call_1", "kind": "execute", "title": "run_cmd", "status": "in_progress", "rawInput": {"command": "ls"}}},
        }) + "\\n")
        sys.stdout.flush()
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "id": 500, "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {"toolCallId": "call_1", "kind": "execute", "title": "run_cmd", "rawInput": {"command": "ls"}},
                "options": [{"optionId": "allow_once", "name": "Allow", "kind": "allow_once"}, {"optionId": "reject_once", "name": "Reject", "kind": "reject_once"}],
            },
        }) + "\\n")
        sys.stdout.flush()
        perm = json.loads(sys.stdin.readline())
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "method": "session/update",
            "params": {"sessionId": sid, "update": {"sessionUpdate": "tool_call_update", "toolCallId": "call_1", "kind": "execute", "title": "run_cmd", "status": "completed", "rawOutput": {"stdout": "README.md"}}},
        }) + "\\n")
        if "fail_once_after_tool" in prompt_txt:
            flag = sid + "_failed_once"
            if flag not in globals():
                globals()[flag] = True
                sys.stdout.write(json.dumps({
                    "jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32001, "message": "transient stream error after tool"},
                }) + "\\n")
                sys.stdout.flush()
                continue
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "method": "session/update",
            "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"Done ({perm['result']['outcome']['outcome']})."}}},
        }) + "\\n")
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0", "id": req_id,
            "result": {"stopReason": "end_turn", "usage": {"inputTokens": 250, "outputTokens": 40, "cachedReadTokens": 100}},
        }) + "\\n")
        sys.stdout.flush()
""").strip()


@pytest.mark.asyncio
async def test_acp_hub_run_approval_and_projection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    srv_script = tmp_path / "hub_acp.py"
    srv_script.write_text(HUB_MOCK_ACP_PY, encoding="utf-8")
    register_acp_profile(AcpAgentProfile(
        id="test_mock_acp",
        display_name="Mock ACP",
        default_command=sys.executable,
        default_args=(str(srv_script),),
        dialect_id="generic",
    ))
    monkeypatch.setitem(
        BUILTIN_PROFILES,
        "test_mock_acp",
        BUILTIN_PROFILES["test_mock_acp"],
    )

    store = SQLiteStore(tmp_path / "hub.sqlite3")
    hosts = HostRegistry(discover_ssh_config=False)
    hosts.register(hosts.get_config("local").model_copy(update={"workspace": str(tmp_path)}))
    harness = acp_harness(tmp_path, profile_id="test_mock_acp", store=store)
    hub = ControlPlaneHub(harness=harness, hosts=hosts)
    await hub.hydrate_from_store()

    try:
        test_res = await hub.handle_command({
            "type": "cmd.settings.test_acp",
            "payload": {"profile": "test_mock_acp"},
        })
        assert test_res["ok"] is True
        assert test_res["models"] == ["acp-model-a", "acp-model-b"]
        assert test_res["efforts"] == ["low", "high"]

        await hub.handle_command({
            "type": "cmd.settings.update",
            "payload": {
                "execution_mode": "acp",
                "acp": {
                    "profile": "test_mock_acp",
                    "model": "acp-model-b",
                    "effort": "high",
                    "expose_nanotask_mcp": False,
                    "permission_mode": "ask",
                },
            },
        })

        start_res = await hub.handle_command({
            "type": "cmd.run.start",
            "payload": {"prompt": "Inspect workspace"},
        })
        rid = str(start_res["run_id"])

        # Wait for approval pause
        for _ in range(100):
            run_view = hub.projection.snapshot.runs[rid]
            if run_view.status == "waiting_approval":
                break
            await asyncio.sleep(0.05)
        else:
            pytest.fail("ACP run did not reach waiting_approval")

        assert hub.projection.snapshot.runs[rid].pending_approval is not None
        assert hub.projection.snapshot.runs[rid].pending_approval.tool == "run_cmd"

        await hub.handle_command({
            "type": "cmd.approval.decide",
            "payload": {"run_id": rid, "approve": True},
        })

        handle = hub.supervisor.get(rid)
        assert handle is not None
        res = await handle.wait()
        assert res.status.value == "completed"
        assert "Done (selected)." in res.final_text

        final_view = hub.projection.snapshot.runs[rid]
        assert final_view.execution_mode == "acp"
        assert final_view.model == "acp-model-b"
        assert final_view.pending_approval is None
        assert final_view.human_request_reason == ""
        assert final_view.context.last_real_input_tokens == 250
        assert final_view.context.last_cached_tokens == 100
        assert len(final_view.tool_calls) == 1
        assert final_view.tool_calls[0].output == "README.md"

        # Second turn in the SAME thread must reuse acp_sess_1 via session/load
        tid = final_view.thread_id
        start2 = await hub.handle_command({
            "type": "cmd.run.start",
            "payload": {"prompt": "turn2_check", "thread_id": tid},
        })
        rid2 = str(start2["run_id"])
        handle2 = hub.supervisor.get(rid2)
        assert handle2 is not None
        res2 = await handle2.wait()
        assert res2.final_text == "Reused acp_sess_1"
        view2 = hub.projection.snapshot.runs[rid2]
        assert hub.projection.snapshot.settings.custom_system_prompt == ""
        assert view2.context.last_real_input_tokens == 400000
        assert view2.context.occupancy_pct == 78.1
        assert view2.context.cache_hit_pct == 98.7
        assert view2.context.total_tokens == 2755000
        assert view2.mission is not None
        assert [(p.title, p.status) for p in view2.mission.phases] == [
            ("Step A", "completed"),
            ("Step B", "in_progress"),
            ("Step C", "planned"),
        ]

        # A run that fails AFTER a completed tool call must still be resumable from checkpoint!
        from nanotask.acp import AcpError

        start3 = await hub.handle_command({
            "type": "cmd.run.start",
            "payload": {"prompt": "fail_once_after_tool", "thread_id": tid},
        })
        rid3 = str(start3["run_id"])
        for _ in range(100):
            if hub.projection.snapshot.runs[rid3].status == "waiting_approval":
                break
            await asyncio.sleep(0.05)
        await hub.handle_command({
            "type": "cmd.approval.decide",
            "payload": {"run_id": rid3, "approve": True},
        })
        handle3 = hub.supervisor.get(rid3)
        assert handle3 is not None
        with pytest.raises(AcpError, match="transient stream error after tool"):
            await handle3.wait()
        assert hub.projection.snapshot.runs[rid3].status == "failed"
        assert hub.projection.snapshot.runs[rid3].can_resume is True

        await hub.handle_command({"type": "cmd.run.resume", "payload": {"run_id": rid3}})
        for _ in range(100):
            if hub.projection.snapshot.runs[rid3].status == "waiting_approval":
                break
            await asyncio.sleep(0.05)
        await hub.handle_command({
            "type": "cmd.approval.decide",
            "payload": {"run_id": rid3, "approve": True},
        })
        resumed3 = hub.supervisor.get(rid3)
        assert resumed3 is not None
        res3 = await resumed3.wait()
        assert res3.status.value == "completed"
    finally:
        await hub.close()
        store.close()
