"""Tests for nanotask/server/mcp_bridge.py tool filtering, SSH exposure, and PolicyPack enforcement."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nanotask.server.mcp_bridge import build_bridge_toolkit


@pytest.mark.asyncio
async def test_mcp_bridge_scope_readonly_and_secret_redaction(tmp_path: Path) -> None:
    hosts_json = json.dumps([
        {"id": "ssh://mac", "mode": "ssh_agentless", "host": "mac", "workspace": "/Users/dev"}
    ])

    ro_toolkit = await build_bridge_toolkit(
        workspace=tmp_path,
        scope="remote_and_selfdev",
        read_only=True,
        hosts_json=hosts_json,
    )
    try:
        names = {s.name for s in ro_toolkit.list_specs()}
        assert "host_list" in names
        assert "host_connect" in names
        assert "host_transfer" not in names
        assert "nt_read" in names
        assert "nt_write" not in names
        assert "nt_exec" not in names
        assert "selfdev_reload" not in names

        listed_raw, is_err = await ro_toolkit.call_tool("host_list", {})
        assert not is_err
        listed = json.loads(listed_raw)
        assert any(item["id"] == "ssh://mac" for item in listed)
    finally:
        await ro_toolkit.close()

    rw_toolkit = await build_bridge_toolkit(
        workspace=tmp_path,
        scope="all",
        read_only=False,
        deny_tools=("write",),
        redact_secrets=True,
    )
    try:
        secret_file = tmp_path / "creds.txt"
        secret_file.write_text("OPENAI_API_KEY=sk-1234567890abcdef1234567890abcdef", encoding="utf-8")

        names = {s.name for s in rw_toolkit.list_specs()}
        assert "nt_read" in names
        assert "nt_exec" in names

        read_out, is_err = await rw_toolkit.call_tool("nt_read", {"path": "creds.txt"})
        assert not is_err
        assert "sk-1234567890abcdef" not in read_out

        denied_out, denied_err = await rw_toolkit.call_tool("nt_write", {"path": "x.txt", "content": "hi"})
        assert denied_err is True
        assert "Denied by policy" in denied_out
    finally:
        await rw_toolkit.close()


@pytest.mark.asyncio
async def test_mcp_bridge_exposes_selfdev_reload_and_ui_state_with_hub_url(tmp_path: Path) -> None:
    from aiohttp import web

    async def handle_reload(request: web.Request) -> web.Response:
        body = await request.json()
        assert request.headers.get("Authorization") == "Bearer secret_tok"
        return web.json_response(
            {"ok": False, "supervised": False, "reason": body.get("reason", "")},
            status=409,
        )

    async def handle_ui_state(request: web.Request) -> web.Response:
        assert request.headers.get("Authorization") == "Bearer secret_tok"
        return web.json_response({"projection": {"seq": 7}})

    app = web.Application()
    app.add_routes([
        web.post("/api/selfdev/reload", handle_reload),
        web.get("/api/debug/ui-state", handle_ui_state),
    ])
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    toolkit = await build_bridge_toolkit(
        workspace=tmp_path,
        scope="remote_and_selfdev",
        read_only=False,
        self_dev_enabled=True,
        hub_url=f"http://127.0.0.1:{port}",
        hub_token="secret_tok",
    )
    try:
        names = {s.name for s in toolkit.list_specs()}
        assert "selfdev_reload" in names
        assert "ui_state_inspect" in names

        reload_out, reload_err = await toolkit.call_tool("selfdev_reload", {"reason": "test reload"})
        assert not reload_err
        reload_data = json.loads(reload_out)
        assert reload_data["supervised"] is False
        assert "--supervised" in reload_data["message"]

        ui_out, ui_err = await toolkit.call_tool("ui_state_inspect", {"diff": False})
        assert not ui_err
        assert json.loads(ui_out)["projection"]["seq"] == 7
    finally:
        await toolkit.close()
        await runner.cleanup()
