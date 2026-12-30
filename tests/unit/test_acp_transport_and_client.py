"""Tests for StdioJsonRpcTransport, AcpClient, and AcpSessionPool using a mock stdio ACP server."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from nanotask.acp import (
    AcpClient,
    AcpError,
    AcpSessionPool,
    McpEnvVar,
    McpServerStdio,
    PermissionRequestParams,
    SessionHandlers,
    get_acp_dialect,
    get_acp_profile,
)

MOCK_ACP_SERVER_PY = textwrap.dedent("""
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
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": 1,
                "agentInfo": {"name": "Mock ACP Server", "version": "1.0.0"},
                "agentCapabilities": {
                    "loadSession": True,
                    "promptCapabilities": {"image": True, "embeddedContext": False},
                    "sessionCapabilities": {"list": {}, "resume": {}},
                },
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "session/new":
        mcp_count = len(params.get("mcpServers") or [])
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "sessionId": f"sess_mcp_{mcp_count}",
                "models": {
                    "currentModelId": "mock-pro",
                    "availableModels": [{"modelId": "mock-pro"}, {"modelId": "mock-fast"}],
                },
                "configOptions": [
                    {
                        "id": "effort",
                        "category": "reasoning_effort",
                        "currentValue": "medium",
                        "options": [{"value": "low"}, {"value": "medium"}, {"value": "high"}],
                    }
                ],
            },
        }
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "session/load":
        sid = params["sessionId"]
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"sessionId": sid}}
        sys.stdout.write(json.dumps(resp) + "\\n")
        sys.stdout.flush()
    elif method == "session/set_model":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {}}) + "\\n")
        sys.stdout.flush()
    elif method == "session/prompt":
        sid = params["sessionId"]
        text = "".join(b.get("text", "") for b in params.get("prompt", []) if b.get("type") == "text")
        if text == "trigger_error":
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "Authentication required"}}) + "\\n")
            sys.stdout.flush()
            continue

        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hello "}}},
        }) + "\\n")
        sys.stdout.flush()

        # Ask permission from client
        perm_req = {
            "jsonrpc": "2.0",
            "id": 999,
            "method": "session/request_permission",
            "params": {
                "sessionId": sid,
                "toolCall": {"toolCallId": "tc_1", "kind": "execute", "title": "exec", "rawInput": {"command": "echo ok"}},
                "options": [
                    {"optionId": "allow_1", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "deny_1", "name": "Deny", "kind": "reject_once"},
                ],
            },
        }
        sys.stdout.write(json.dumps(perm_req) + "\\n")
        sys.stdout.flush()
        perm_reply = json.loads(sys.stdin.readline())
        outcome = perm_reply["result"]["outcome"]

        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {"sessionId": sid, "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": f"perm={outcome['outcome']}"}}},
        }) + "\\n")
        sys.stdout.write(json.dumps({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"stopReason": "end_turn", "usage": {"inputTokens": 100, "outputTokens": 20}},
        }) + "\\n")
        sys.stdout.flush()
""").strip()


@pytest.mark.asyncio
async def test_acp_client_handshake_prompt_permission_and_pool(tmp_path: Path) -> None:
    srv_script = tmp_path / "mock_acp.py"
    srv_script.write_text(MOCK_ACP_SERVER_PY, encoding="utf-8")

    pool = AcpSessionPool()
    try:
        client1 = await pool.acquire(
            profile_id="custom_acp",
            command=sys.executable,
            extra_args=(str(srv_script),),
            cwd=tmp_path,
        )
        # Re-acquire with identical params reuses warm process
        client2 = await pool.acquire(
            profile_id="custom_acp",
            command=sys.executable,
            extra_args=(str(srv_script),),
            cwd=tmp_path,
        )
        assert client1 is client2
        assert client1.initialized is not None
        assert client1.initialized.agent_info.name == "Mock ACP Server"

        sess = await client1.new_session(
            str(tmp_path),
            mcp_servers=[McpServerStdio(name="nanotask", command="python", args=["-m", "nanotask"], env=[McpEnvVar(name="FOO", value="1")])],
        )
        assert sess.session_id == "sess_mcp_1"
        assert sess.models is not None
        assert [m.model_id for m in sess.models.available_models] == ["mock-pro", "mock-fast"]

        chunks: list[str] = []

        async def _on_update(u: dict[str, Any]) -> None:
            if u.get("sessionUpdate") == "agent_message_chunk":
                chunks.append(str(u["content"]["text"]))

        async def _on_perm(req: PermissionRequestParams) -> dict[str, Any]:
            assert req.tool_call["toolCallId"] == "tc_1"
            return {"outcome": {"outcome": "selected", "optionId": req.options[0].option_id}}

        client1.bind_session(sess.session_id, SessionHandlers(on_update=_on_update, on_permission=_on_perm))
        res = await client1.prompt(sess.session_id, [{"type": "text", "text": "go"}])
        assert res.stop_reason == "end_turn"
        assert res.usage is not None and res.usage.input_tokens == 100
        assert "".join(chunks) == "Hello perm=selected"

        with pytest.raises(AcpError) as exc_info:
            await client1.prompt(sess.session_id, [{"type": "text", "text": "trigger_error"}])
        assert exc_info.value.code == -32000
    finally:
        await pool.close_all()


@pytest.mark.asyncio
async def test_acp_client_rejects_mismatched_agent_name(tmp_path: Path) -> None:
    srv_script = tmp_path / "mock_acp.py"
    srv_script.write_text(MOCK_ACP_SERVER_PY, encoding="utf-8")
    base = get_acp_profile("antigravity")
    from nanotask.acp import AcpAgentProfile
    profile = AcpAgentProfile(
        id="antigravity_test",
        display_name="Antigravity Test",
        default_command=sys.executable,
        default_args=(),
        dialect_id=base.dialect_id,
        expected_agent_name=base.expected_agent_name,
        min_version=base.min_version,
    )
    dialect = get_acp_dialect(profile.dialect_id)
    client = AcpClient(profile, dialect, command=sys.executable, extra_args=(str(srv_script),), cwd=tmp_path)
    try:
        with pytest.raises(AcpError, match="Expected ACP agent"):
            await client.connect()
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_stdio_transport_handles_large_ndjson_frames_over_64k(tmp_path: Path) -> None:
    big_srv = tmp_path / "big_frame_acp.py"
    big_srv.write_text(
        textwrap.dedent("""
        import json, sys
        for raw in sys.stdin:
            msg = json.loads(raw)
            req_id = msg.get("id")
            if msg.get("method") == "big_echo":
                payload = "X" * 200_000
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": {"data": payload}}) + "\\n")
                sys.stdout.flush()
        """).strip(),
        encoding="utf-8",
    )
    from nanotask.acp.transport import StdioJsonRpcTransport

    tr = StdioJsonRpcTransport([sys.executable, str(big_srv)], cwd=tmp_path)
    await tr.start()
    try:
        res = await tr.request("big_echo", {})
        assert len(res["data"]) == 200_000
    finally:
        await tr.close()
