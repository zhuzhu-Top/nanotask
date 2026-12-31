"""Native asyncssh connection pooling, ~/.ssh/config parsing, and Remote Daemon tunnel."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import shlex
import socket
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from weakref import WeakKeyDictionary

import asyncssh

from nanotask.platform.encoding import decode_output


@dataclass(frozen=True, slots=True)
class SSHHostConfig:
    alias: str
    hostname: str
    user: str = ""
    port: int = 22
    identity_file: str = ""
    proxy_jump: str = ""


@dataclass(frozen=True, slots=True)
class SSHEndpoint:
    """Normalized SSH connection descriptor used as a connection-pool key."""

    host: str
    port: int | None = None
    identity_file: str | None = None
    password: str | None = None

    @property
    def pool_key(self) -> tuple[str, int | None, str, str]:
        ident = str(Path(self.identity_file).expanduser()) if self.identity_file else ""
        pwd_hash = hashlib.sha256(self.password.encode("utf-8")).hexdigest() if self.password else ""
        return (self.host.strip(), self.port, ident, pwd_hash)


def parse_ssh_config(config_path: str | Path | None = None) -> list[SSHHostConfig]:
    """Parse ~/.ssh/config Host blocks for UI host discovery."""
    path = Path(config_path) if config_path is not None else Path.home() / ".ssh" / "config"
    if not path.exists():
        return []

    hosts: list[SSHHostConfig] = []
    current_aliases: list[str] = []
    props: dict[str, str] = {}

    def flush() -> None:
        for alias in current_aliases:
            if any(ch in alias for ch in "*?!"):
                continue
            port_str = props.get("port", "22")
            port = int(port_str) if port_str.isdigit() else 22
            hosts.append(
                SSHHostConfig(
                    alias=alias,
                    hostname=props.get("hostname", alias),
                    user=props.get("user", ""),
                    port=port,
                    identity_file=props.get("identityfile", ""),
                    proxy_jump=props.get("proxyjump", ""),
                )
            )

    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        key, val = parts[0].casefold(), parts[1].strip()
        if key == "host":
            flush()
            current_aliases = val.split()
            props = {}
        elif current_aliases and key not in props:
            props[key] = val
    flush()
    return hosts


def build_asyncssh_connect_kwargs(
    endpoint: SSHEndpoint,
    *,
    connect_timeout: float = 10.0,
) -> tuple[str, dict[str, Any]]:
    """Build (host, kwargs) for asyncssh.connect() from an SSHEndpoint."""
    raw = endpoint.host.strip()
    username: str | None = None
    hostname = raw
    if "@" in raw:
        user_part, host_part = raw.rsplit("@", 1)
        if user_part and host_part:
            username = user_part
            hostname = host_part

    kwargs: dict[str, Any] = {
        "known_hosts": None,
        "keepalive_interval": 15,
        "keepalive_count_max": 3,
        "connect_timeout": connect_timeout,
    }
    if username is not None:
        kwargs["username"] = username
    if endpoint.port is not None:
        kwargs["port"] = endpoint.port
    if endpoint.identity_file:
        kwargs["client_keys"] = [str(Path(endpoint.identity_file).expanduser())]
    if endpoint.password:
        kwargs["password"] = endpoint.password
    return hostname, kwargs


@dataclass(slots=True)
class _PooledEntry:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    conn: asyncssh.SSHClientConnection | None = None
    sftp: asyncssh.SFTPClient | None = None


class SSHConnectionPool:
    """Per-event-loop persistent asyncssh connection & SFTP client pool."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, int | None, str, str], _PooledEntry] = {}

    def _entry(self, endpoint: SSHEndpoint) -> _PooledEntry:
        key = endpoint.pool_key
        entry = self._entries.get(key)
        if entry is None:
            entry = _PooledEntry()
            self._entries[key] = entry
        return entry

    def is_connected(self, endpoint: SSHEndpoint) -> bool:
        entry = self._entries.get(endpoint.pool_key)
        return entry is not None and entry.conn is not None and not entry.conn.is_closed()

    async def acquire_connection(
        self,
        endpoint: SSHEndpoint,
        *,
        connect_timeout: float = 10.0,
    ) -> asyncssh.SSHClientConnection:
        entry = self._entry(endpoint)
        conn = entry.conn
        if conn is not None and not conn.is_closed():
            return conn
        async with entry.lock:
            if entry.conn is not None and not entry.conn.is_closed():
                return entry.conn
            await self._close_entry_locked(entry)
            hostname, kwargs = build_asyncssh_connect_kwargs(
                endpoint, connect_timeout=connect_timeout
            )
            try:
                entry.conn = await asyncssh.connect(hostname, **kwargs)
            except TimeoutError as exc:
                raise TimeoutError(
                    f"SSH connection to '{endpoint.host}' timed out after {connect_timeout:.0f}s"
                ) from exc
            return entry.conn

    async def acquire_sftp(
        self,
        endpoint: SSHEndpoint,
        *,
        connect_timeout: float = 10.0,
    ) -> asyncssh.SFTPClient:
        entry = self._entry(endpoint)
        if entry.conn is not None and not entry.conn.is_closed() and entry.sftp is not None:
            return entry.sftp
        async with entry.lock:
            if entry.conn is None or entry.conn.is_closed():
                await self._close_entry_locked(entry)
                hostname, kwargs = build_asyncssh_connect_kwargs(
                    endpoint, connect_timeout=connect_timeout
                )
                try:
                    entry.conn = await asyncssh.connect(hostname, **kwargs)
                except TimeoutError as exc:
                    raise TimeoutError(
                        f"SSH connection to '{endpoint.host}' timed out after {connect_timeout:.0f}s"
                    ) from exc
            if entry.sftp is not None:
                return entry.sftp
            try:
                entry.sftp = await asyncio.wait_for(entry.conn.start_sftp_client(), timeout=connect_timeout)
            except (TimeoutError, asyncssh.Error, OSError) as exc:
                raise OSError(
                    f"SFTP subsystem unavailable on '{endpoint.host}': {exc}"
                ) from exc
            return entry.sftp

    async def invalidate(self, endpoint: SSHEndpoint) -> None:
        entry = self._entries.get(endpoint.pool_key)
        if entry is None:
            return
        async with entry.lock:
            await self._close_entry_locked(entry)

    async def close_endpoint(self, endpoint: SSHEndpoint) -> None:
        entry = self._entries.pop(endpoint.pool_key, None)
        if entry is None:
            return
        async with entry.lock:
            await self._close_entry_locked(entry)

    async def close_all(self) -> None:
        entries = list(self._entries.values())
        self._entries.clear()
        for entry in entries:
            async with entry.lock:
                await self._close_entry_locked(entry)

    @staticmethod
    async def _close_entry_locked(entry: _PooledEntry) -> None:
        sftp, entry.sftp = entry.sftp, None
        if sftp is not None:
            with contextlib.suppress(Exception):
                sftp.exit()
                await sftp.wait_closed()
        conn, entry.conn = entry.conn, None
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
                await conn.wait_closed()


_POOLS: WeakKeyDictionary[asyncio.AbstractEventLoop, SSHConnectionPool] = WeakKeyDictionary()


def get_ssh_pool() -> SSHConnectionPool:
    """Return the shared SSHConnectionPool bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    pool = _POOLS.get(loop)
    if pool is None:
        pool = SSHConnectionPool()
        _POOLS[loop] = pool
    return pool


def is_ssh_endpoint_connected(endpoint: SSHEndpoint) -> bool:
    """Return True if the active event loop currently holds a live connection to endpoint."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    pool = _POOLS.get(loop)
    return pool.is_connected(endpoint) if pool is not None else False


async def close_ssh_pool() -> None:
    """Close all pooled asyncssh connections on the currently running event loop."""
    loop = asyncio.get_running_loop()
    pool = _POOLS.pop(loop, None)
    if pool is not None:
        await pool.close_all()


def pick_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class RemoteDaemonTunnel:
    """Mode A SSH host: launches remote headless `nanotask daemon` over an asyncssh loopback tunnel."""

    def __init__(
        self,
        host: str,
        *,
        remote_python: str = "python3",
        remote_port: int | None = None,
        local_port: int | None = None,
        port: int | None = None,
        identity_file: str | None = None,
        password: str | None = None,
    ) -> None:
        self.host = host
        self.remote_python = remote_python
        self.local_port = local_port or pick_free_loopback_port()
        self.remote_port = remote_port or self.local_port
        self.ssh_port = port
        self.identity_file = identity_file
        self.password = password or None
        self._conn: asyncssh.SSHClientConnection | None = None
        self._listener: asyncssh.SSHListener | None = None
        self._process: asyncssh.SSHClientProcess[bytes] | None = None
        self.token: str = ""

    @property
    def endpoint(self) -> SSHEndpoint:
        return SSHEndpoint(
            host=self.host,
            port=self.ssh_port,
            identity_file=self.identity_file,
            password=self.password,
        )

    @property
    def local_ws_url(self) -> str:
        return f"ws://127.0.0.1:{self.local_port}/ws"

    @property
    def is_running(self) -> bool:
        return (
            self._conn is not None
            and not self._conn.is_closed()
            and self._process is not None
            and self._process.returncode is None
        )

    def build_remote_daemon_command(self) -> str:
        return (
            f"{shlex.quote(self.remote_python)} -m nanotask.cli.main daemon "
            f"--host 127.0.0.1 --port {self.remote_port}"
        )

    async def start(self, *, ready_timeout: float = 20.0) -> str:
        if self.is_running:
            return self.token
        hostname, kwargs = build_asyncssh_connect_kwargs(self.endpoint)
        try:
            self._conn = await asyncssh.connect(hostname, **kwargs)
            self._listener = await self._conn.forward_local_port(
                "127.0.0.1", self.local_port, "127.0.0.1", self.remote_port
            )
            self._process = await self._conn.create_process(
                self.build_remote_daemon_command(), encoding=None
            )
            line = await asyncio.wait_for(
                self._process.stdout.readline(), timeout=ready_timeout
            )
        except TimeoutError as exc:
            await self.close()
            raise TimeoutError(
                f"Remote nanotask daemon on '{self.host}' did not report ready within {ready_timeout}s"
            ) from exc
        except Exception:
            await self.close()
            raise

        text = decode_output(line).strip()
        if not text.startswith("READY "):
            stderr_bytes = b""
            with contextlib.suppress(TimeoutError, OSError, asyncssh.Error):
                stderr_bytes = await asyncio.wait_for(
                    self._process.stderr.read(4096), timeout=1.0
                )
            await self.close()
            raise RuntimeError(
                f"Remote daemon handshake failed on '{self.host}': {text or decode_output(stderr_bytes)}"
            )
        self.token = text.removeprefix("READY ").strip()
        return self.token

    async def close(self) -> None:
        proc, self._process = self._process, None
        if proc is not None:
            with contextlib.suppress(Exception):
                proc.terminate()
                proc.close()
                await asyncio.wait_for(proc.wait_closed(), timeout=2.0)
        listener, self._listener = self._listener, None
        if listener is not None:
            with contextlib.suppress(Exception):
                listener.close()
                await listener.wait_closed()
        conn, self._conn = self._conn, None
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.close()
                await conn.wait_closed()
