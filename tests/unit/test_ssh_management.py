"""Unit tests for SSH host upsert/delete/persistence, asyncssh pooling, and native SSH PTY."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import asyncssh
import pytest

from nanotask.app import HarnessBuilder, HostConfig, HostRegistry, RunSupervisor
from nanotask.core import ReplayProvider
from nanotask.platform import (
    LocalTarget,
    SSHConnectionPool,
    SSHEndpoint,
    SSHPTYSession,
    build_asyncssh_connect_kwargs,
    build_remote_shell_command,
)
from nanotask.server import ControlPlaneHub
from nanotask.storage import SQLiteStore


async def test_ssh_host_upsert_delete_and_sqlite_persistence(tmp_path: Path) -> None:
    db = tmp_path / "nanotask.db"
    harness = (
        HarnessBuilder()
        .with_provider(ReplayProvider([]))
        .with_target(LocalTarget(tmp_path))
        .with_store(SQLiteStore(db))
        .build()
    )
    hosts = HostRegistry(
        [
            HostConfig(id="local", mode="local", workspace=str(tmp_path)),
            HostConfig(id="ssh://old-box", mode="ssh_agentless", host="old-box", workspace="/"),
        ],
        discover_ssh_config=False,
    )
    hub = ControlPlaneHub(harness=harness, supervisor=RunSupervisor(), hosts=hosts)
    await hub.hydrate_from_store()

    # 1. Upsert passwordless Android SSH host (auto_test=False for offline unit test)
    res1 = await hub.handle_command({
        "type": "cmd.host.upsert",
        "payload": {
            "id": "android",
            "host": "root@192.0.2.12",
            "workspace": "/data/ssh/root",
            "auto_test": False,
        },
    })
    assert res1["ok"] is True

    # 2. Upsert password-protected macOS SSH host; password must NOT leak into HostView
    res2 = await hub.handle_command({
        "type": "cmd.host.upsert",
        "payload": {
            "id": "mac",
            "host": "mac",
            "password": "test-pass",
            "workspace": "/Users/devuser",
            "auto_test": False,
        },
    })
    assert res2["ok"] is True

    views = {h.id: h for h in hub.projection.snapshot.hosts}
    assert "ssh://android" in views
    assert views["ssh://android"].has_password is False
    assert "ssh://mac" in views
    assert views["ssh://mac"].has_password is True
    assert "test-pass" not in views["ssh://mac"].model_dump_json()

    # 3. Delete ssh://old-box and switch-fallback check
    await hub.handle_command({"type": "cmd.host.switch", "payload": {"host_id": "ssh://old-box"}})
    assert hub.projection.snapshot.active_host_id == "ssh://old-box"
    del_res = await hub.handle_command({"type": "cmd.host.delete", "payload": {"host_id": "ssh://old-box"}})
    assert del_res["ok"] is True
    assert del_res["removed"] is True
    assert hub.projection.snapshot.active_host_id == "local"
    assert all(h.id != "ssh://old-box" for h in hub.projection.snapshot.hosts)

    # 4. Restart simulation: fresh HostRegistry + hydrate_from_store restores custom hosts & keeps deleted host hidden
    hosts2 = HostRegistry(
        [
            HostConfig(id="local", mode="local", workspace=str(tmp_path)),
            HostConfig(id="ssh://old-box", mode="ssh_agentless", host="old-box", workspace="/"),
        ],
        discover_ssh_config=False,
    )
    hub2 = ControlPlaneHub(harness=harness, supervisor=RunSupervisor(), hosts=hosts2)
    await hub2.hydrate_from_store()
    ids2 = {h.id for h in hub2.projection.snapshot.hosts}
    assert "ssh://old-box" not in ids2
    assert "ssh://android" in ids2
    assert "ssh://mac" in ids2
    assert hosts2.get_config("ssh://mac").password == "test-pass"


def test_asyncssh_connect_kwargs_and_remote_shell_command() -> None:
    host, kwargs = build_asyncssh_connect_kwargs(SSHEndpoint(host="root@192.0.2.12"))
    assert host == "192.0.2.12"
    assert kwargs["username"] == "root"
    assert kwargs["known_hosts"] is None
    assert "password" not in kwargs

    host2, kwargs2 = build_asyncssh_connect_kwargs(
        SSHEndpoint(host="mac", port=2222, identity_file="~/.ssh/id_ed25519", password="test-pass")
    )
    assert host2 == "mac"
    assert "username" not in kwargs2
    assert kwargs2["port"] == 2222
    assert kwargs2["password"] == "test-pass"
    assert len(kwargs2["client_keys"]) == 1

    cmd = build_remote_shell_command("/data/ssh/root")
    assert cmd is not None
    assert "/system/bin/sh" in cmd
    assert build_remote_shell_command("/") is None


async def test_ssh_connection_pool_reuse_and_sftp_unavailable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    connect_calls = 0

    class FakeSFTP:
        def __init__(self) -> None:
            self.closed = False

        def exit(self) -> None:
            self.closed = True

        async def wait_closed(self) -> None:
            return None

    class FakeConn:
        def __init__(self, *, allow_sftp: bool = True) -> None:
            self._closed = False
            self._allow_sftp = allow_sftp
            self.sftp_starts = 0

        def is_closed(self) -> bool:
            return self._closed

        async def start_sftp_client(self) -> FakeSFTP:
            self.sftp_starts += 1
            if not self._allow_sftp:
                raise asyncssh.ChannelOpenError(1, "sftp subsystem not found")
            return FakeSFTP()

        def close(self) -> None:
            self._closed = True

        async def wait_closed(self) -> None:
            return None

    allow_sftp = True

    async def fake_connect(host: str, **kwargs: Any) -> FakeConn:
        nonlocal connect_calls
        connect_calls += 1
        return FakeConn(allow_sftp=allow_sftp)

    monkeypatch.setattr(asyncssh, "connect", fake_connect)
    pool = SSHConnectionPool()
    ep = SSHEndpoint(host="root@192.0.2.12")

    c1 = await pool.acquire_connection(ep)
    c2 = await pool.acquire_connection(ep)
    assert c1 is c2
    assert connect_calls == 1
    assert pool.is_connected(ep) is True

    s1 = await pool.acquire_sftp(ep)
    s2 = await pool.acquire_sftp(ep)
    assert s1 is s2
    await pool.close_all()
    assert pool.is_connected(ep) is False

    # When remote sshd lacks sftp-server, acquire_sftp raises a clear OSError
    allow_sftp = False
    ep_no_sftp = SSHEndpoint(host="root@192.0.2.99")
    with pytest.raises(OSError, match="SFTP subsystem unavailable"):
        await pool.acquire_sftp(ep_no_sftp)
    await pool.close_all()


async def test_ssh_pty_session_streams_and_resizes_natively(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeStdin:
        def __init__(self) -> None:
            self.written: list[bytes] = []

        def write(self, data: bytes) -> None:
            self.written.append(data)

    class FakeStdout:
        def __init__(self) -> None:
            self._chunks: asyncio.Queue[bytes] = asyncio.Queue()
            self._chunks.put_nowait(b"welcome\r\n")

        async def read(self, _n: int) -> bytes:
            return await self._chunks.get()

        def finish(self) -> None:
            self._chunks.put_nowait(b"")

    class FakeProcess:
        def __init__(self) -> None:
            self.stdin = FakeStdin()
            self.stdout = FakeStdout()
            self.returncode: int | None = None
            self.sizes: list[tuple[int, int]] = []

        def change_terminal_size(self, width: int, height: int) -> None:
            self.sizes.append((width, height))

        async def wait(self) -> None:
            self.returncode = 0

        def terminate(self) -> None:
            self.returncode = 0
            self.stdout.finish()

        def close(self) -> None:
            self.stdout.finish()

    fake_proc = FakeProcess()
    captured_create: dict[str, Any] = {}

    class FakeConn:
        async def create_process(self, *args: Any, **kwargs: Any) -> FakeProcess:
            captured_create["args"] = args
            captured_create["kwargs"] = kwargs
            return fake_proc

    class FakePool:
        async def acquire_connection(self, endpoint: SSHEndpoint) -> FakeConn:
            return FakeConn()

    monkeypatch.setattr("nanotask.platform.pty.get_ssh_pool", lambda: FakePool())
    session = SSHPTYSession(endpoint=SSHEndpoint(host="mac"), workspace="/Users/dev", cols=100, rows=30)
    await session.start()
    assert captured_create["kwargs"]["term_type"] == "xterm-256color"
    assert captured_create["kwargs"]["term_size"] == (100, 30)

    loop = asyncio.get_running_loop()
    sub_id, replay, queue = session.subscribe(loop)
    chunk = await asyncio.wait_for(queue.get(), timeout=2.0)
    got = replay + (chunk or "")
    assert "welcome" in got

    session.write("ls\r")
    assert fake_proc.stdin.written == [b"ls\r"]
    session.resize(140, 40)
    assert fake_proc.sizes == [(140, 40)]

    session.unsubscribe(sub_id)
    session.close()
    assert session.is_alive is False


@pytest.mark.asyncio
async def test_ssh_host_edit_ip_updates_id_and_preserves_custom_alias(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from nanotask.app import HarnessBuilder, HostConfig, HostRegistry
    from nanotask.core.replay import ReplayProvider
    from nanotask.core.types import ProviderResponse
    from nanotask.server.hub import ControlPlaneHub
    from nanotask.storage import SQLiteStore

    store = SQLiteStore(tmp_path / "hosts.sqlite3")
    hosts = HostRegistry(
        hosts=[
            HostConfig(id="ssh://root@192.168.1.10", mode="ssh_agentless", host="root@192.168.1.10", workspace="/root", password="pw1"),
            HostConfig(id="ssh://android", mode="ssh_agentless", host="root@192.168.1.11", workspace="/data"),
        ],
        discover_ssh_config=False,
    )
    harness = HarnessBuilder().with_store(store).with_provider(ReplayProvider([ProviderResponse(text="ok")])).build()
    hub = ControlPlaneHub(harness=harness, hosts=hosts)
    monkeypatch.setattr(hub, "_test_host", lambda hid: asyncio.sleep(0, result={"ok": True, "host_id": hid}))

    try:
        # 1. Auto-derived IP host: changing host IP renames ssh://id cleanly and preserves saved password
        res1 = await hub.handle_command({
            "type": "cmd.host.upsert",
            "payload": {"previous_id": "ssh://root@192.168.1.10", "host": "root@192.168.1.20", "workspace": "/root", "auto_test": True},
        })
        assert res1["ok"] is True
        with pytest.raises(KeyError):
            hosts.get_config("ssh://root@192.168.1.10")
        new_cfg = hosts.get_config("ssh://root@192.168.1.20")
        assert new_cfg.host == "root@192.168.1.20"
        assert new_cfg.password == "pw1"

        # 2. Custom alias host: changing host IP keeps ssh://android ID while updating underlying IP
        res2 = await hub.handle_command({
            "type": "cmd.host.upsert",
            "payload": {"previous_id": "ssh://android", "host": "root@192.168.1.99", "port": 2222, "auto_test": True},
        })
        assert res2["ok"] is True
        alias_cfg = hosts.get_config("ssh://android")
        assert alias_cfg.host == "root@192.168.1.99"
        assert alias_cfg.port == 2222
    finally:
        await hub.close()
        store.close()
