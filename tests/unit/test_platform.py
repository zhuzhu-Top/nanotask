"""Cross-platform tests for Layer 1 platform/ (sandbox, lock, secrets, process tree, SSH, targets)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path, PurePosixPath
from unittest.mock import AsyncMock

import pytest

from nanotask.core import CancellationToken, RunCancelledError
from nanotask.core.protocols import CommandResult
from nanotask.platform import (
    DirectoryLock,
    DirectoryLockedError,
    EncryptedFileSecretStore,
    EnvSecretStore,
    LocalTarget,
    PathSandbox,
    RemoteDaemonTunnel,
    SandboxViolationError,
    SecretRedactor,
    SecretStoreError,
    SSHTarget,
    decode_stream_chunk,
    parse_ssh_config,
    resolve_app_paths,
    run_command,
    spawn_managed_process,
)


def test_path_sandbox_guards(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    sb = PathSandbox(ws)
    assert sb.display_path(sb.resolve("sub/file.txt", write=True)) == "sub/file.txt"

    with pytest.raises(SandboxViolationError):
        sb.resolve("../outside.txt", write=False)
    with pytest.raises(SandboxViolationError):
        sb.resolve(".git/config", write=True)
    with pytest.raises(SandboxViolationError):
        sb.resolve("bad\x00name.txt", write=False)

    sb_read = PathSandbox(ws, allow_outside_read=True)
    assert sb_read.resolve(outside, write=False) == outside.resolve()
    with pytest.raises(SandboxViolationError):
        sb_read.resolve(outside, write=True)

    # extra_read_roots permits reading offloaded artifacts strictly read-only while blocking other outside paths
    art_dir = tmp_path / "artifacts"
    art_dir.mkdir()
    art_file = art_dir / "out.txt"
    art_file.write_text("offloaded", encoding="utf-8")
    sb_art = PathSandbox(ws, extra_read_roots=(art_dir,))
    assert sb_art.resolve(art_file, write=False) == art_file.resolve()
    with pytest.raises(SandboxViolationError):
        sb_art.resolve(art_file, write=True)
    with pytest.raises(SandboxViolationError):
        sb_art.resolve(outside, write=False)

    if os.name == "nt":
        with pytest.raises(SandboxViolationError):
            sb.resolve("NUL", write=True)
        with pytest.raises(SandboxViolationError):
            sb.resolve(r"\\server\share\x", write=False)


def test_directory_lock_conflict_and_release(tmp_path: Path) -> None:
    lock1 = DirectoryLock(tmp_path)
    lock2 = DirectoryLock(tmp_path)
    lock1.acquire()
    try:
        with pytest.raises(DirectoryLockedError) as exc_info:
            lock2.acquire()
        assert str(os.getpid()) in str(exc_info.value)
    finally:
        lock1.release()

    with lock2:
        pass


def test_secret_stores_and_redactor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Env backend
    monkeypatch.setenv("NANOTASK_SECRET_OPENAI_KEY", "sk-live-999999")
    env_store = EnvSecretStore()
    assert env_store.get("secret://openai_key") == "sk-live-999999"
    with pytest.raises(SecretStoreError):
        env_store.set("secret://openai_key", "nope")

    # EncryptedFile backend
    enc_path = tmp_path / "secrets.enc"
    store = EncryptedFileSecretStore(enc_path, passphrase="correct-horse-battery", iterations=1_000)
    store.set("provider_key", "sk-super-secret-value")
    assert store.get("provider_key") == "sk-super-secret-value"
    raw_enc = enc_path.read_text(encoding="utf-8")
    assert "sk-super-secret-value" not in raw_enc
    envelope = json.loads(raw_enc)
    assert envelope["v"] == 2 and envelope["alg"] == "aes-256-gcm"

    # Tampering with AAD-bound envelope metadata must fail authentication.
    tampered = dict(envelope, iter=999)
    tampered_path = tmp_path / "tampered.enc"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(SecretStoreError):
        EncryptedFileSecretStore(tampered_path, passphrase="correct-horse-battery", iterations=1_000).get(
            "provider_key"
        )

    wrong = EncryptedFileSecretStore(enc_path, passphrase="wrong-passphrase", iterations=1_000)
    with pytest.raises(SecretStoreError):
        wrong.get("provider_key")

    store.delete("provider_key")
    assert store.get("provider_key") is None

    # SecretRedactor
    redactor = SecretRedactor(known_secrets=("my-raw-secret-1234",))
    scrubbed = redactor.redact_value({
        "api_key": "abc",
        "token": "tok_secret",
        "last_real_input_tokens": 1234,
        "msg": "Authorization: Bearer tok_xyz and my-raw-secret-1234",
    })
    assert scrubbed["api_key"] == "[REDACTED]"
    assert scrubbed["token"] == "[REDACTED]"
    assert scrubbed["last_real_input_tokens"] == 1234
    assert "tok_xyz" not in scrubbed["msg"]
    assert "my-raw-secret-1234" not in scrubbed["msg"]


def test_incremental_utf8_stream_decoder() -> None:
    raw = "你好世界".encode()
    # Split mid-character
    part1, consumed1, enc = decode_stream_chunk(raw[:4], final=False)
    assert part1 == "你"
    assert consumed1 == 3
    assert enc == "utf-8"
    part2, consumed2, _ = decode_stream_chunk(raw[consumed1:], final=True, encoding=enc)
    assert part2 == "好世界"
    assert consumed2 == len(raw) - 3


async def test_process_tree_kill_leaves_no_grandchild_orphan(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    # Spawn a parent python process that spawns a long-sleeping grandchild python process
    child_script = (
        "import subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"open(r'{pid_file}', 'w').write(str(p.pid)); "
        "time.sleep(30)"
    )
    managed = await spawn_managed_process([sys.executable, "-c", child_script], cwd=tmp_path)

    deadline = time.monotonic() + 5.0
    while not pid_file.exists() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert pid_file.exists(), "grandchild pid file was not written"
    grandchild_pid = int(pid_file.read_text(encoding="utf-8").strip())

    await managed.terminate_tree(grace_seconds=0.2)
    await asyncio.sleep(0.2)

    assert not _pid_is_alive(grandchild_pid), f"grandchild pid {grandchild_pid} survived tree kill!"


async def test_run_command_timeout_and_cancel(tmp_path: Path) -> None:
    res = await run_command(
        [sys.executable, "-c", "import time; time.sleep(5)"],
        cwd=tmp_path,
        timeout=0.2,
    )
    assert res.timed_out is True

    token = CancellationToken()

    async def cancel_soon() -> None:
        await asyncio.sleep(0.15)
        token.cancel("abort")

    task = asyncio.create_task(cancel_soon())
    with pytest.raises(RunCancelledError):
        await run_command(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            cwd=tmp_path,
            timeout=10.0,
            cancel=token,
        )
    await task


async def test_local_target_crud_and_ssh_parsing(tmp_path: Path) -> None:
    target = LocalTarget(tmp_path)
    await target.write_bytes("dir/hello.txt", b"hello world")
    assert await target.read_bytes("dir/hello.txt") == b"hello world"
    st = await target.stat("dir/hello.txt")
    assert st.exists and st.is_file and st.size == 11
    assert "dir/hello.txt" in await target.glob("*.txt")
    await target.move_path("dir/hello.txt", "dir/renamed.txt")
    assert not (await target.stat("dir/hello.txt")).exists
    await target.delete_path("dir/renamed.txt")
    assert not (await target.stat("dir/renamed.txt")).exists

    # SSH config parsing + SSHTarget path guards + daemon launch command
    ssh_cfg = tmp_path / "ssh_config"
    ssh_cfg.write_text(
        """
# comment
Host gpu-box dev-box
    HostName 10.0.0.5
    User alice
    Port 2222
    IdentityFile ~/.ssh/id_ed25519
    ProxyJump bastion

Host *
    ServerAliveInterval 30
""",
        encoding="utf-8",
    )
    hosts = parse_ssh_config(ssh_cfg)
    assert [h.alias for h in hosts] == ["gpu-box", "dev-box"]
    assert hosts[0].hostname == "10.0.0.5"
    assert hosts[0].port == 2222
    assert hosts[0].proxy_jump == "bastion"

    ssh_target = SSHTarget("gpu-box", "/home/alice/repo")
    assert ssh_target.resolve_remote_path("src/a.py", write=True) == "/home/alice/repo/src/a.py"
    with pytest.raises(SandboxViolationError):
        ssh_target.resolve_remote_path("../../etc/passwd", write=False)
    with pytest.raises(SandboxViolationError):
        ssh_target.resolve_remote_path(".git/HEAD", write=True)

    tunnel = RemoteDaemonTunnel("gpu-box", local_port=18765, remote_port=18765)
    assert tunnel.local_ws_url == "ws://127.0.0.1:18765/ws"

    # AppPaths override
    paths = resolve_app_paths(tmp_path / "custom_home")
    paths.ensure_dirs()
    assert paths.data_dir.is_dir()


async def test_local_target_exec_command(tmp_path: Path) -> None:
    target = LocalTarget(tmp_path)
    cmd_res = await target.exec_command([sys.executable, "-c", "print('ok')"])
    assert cmd_res.exit_code == 0
    assert cmd_res.stdout.strip() == "ok"


class _MemorySFTPFile:
    def __init__(self, files: dict[str, bytes], path: str, mode: str) -> None:
        self._files = files
        self._path = path
        self._mode = mode
        self._buf = bytearray()

    async def __aenter__(self) -> _MemorySFTPFile:
        import asyncssh

        if "r" in self._mode and self._path not in self._files:
            raise asyncssh.SFTPNoSuchFile("not found")
        return self

    async def __aexit__(self, *_: object) -> None:
        if "w" in self._mode:
            self._files[self._path] = bytes(self._buf)

    async def read(self, size: int | None = None) -> bytes:
        raw = self._files[self._path]
        return raw[:size] if size is not None else raw

    async def write(self, data: bytes) -> None:
        self._buf.extend(data)


class _MemorySFTP:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.dirs: set[str] = {"/", "/workspace"}
        self.renames: list[tuple[str, str]] = []

    def open(self, path: str, mode: str, *, encoding: str | None = None) -> _MemorySFTPFile:
        assert encoding is None
        return _MemorySFTPFile(self.files, path, mode)

    async def stat(self, path: str) -> object:
        import stat as stat_mod
        from types import SimpleNamespace

        import asyncssh

        if path in self.dirs:
            return SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)
        if path in self.files:
            return SimpleNamespace(permissions=stat_mod.S_IFREG | 0o644, size=len(self.files[path]))
        raise asyncssh.SFTPNoSuchFile("not found")

    async def lstat(self, path: str) -> object:
        return await self.stat(path)

    async def mkdir(self, path: str) -> None:
        import asyncssh

        if path in self.dirs:
            raise asyncssh.SFTPFileAlreadyExists("exists")
        self.dirs.add(path)

    async def posix_rename(self, src: str, dst: str) -> None:
        self.renames.append((src, dst))
        self.files[dst] = self.files.pop(src)

    async def remove(self, path: str) -> None:
        import asyncssh

        if path not in self.files:
            raise asyncssh.SFTPNoSuchFile("not found")
        self.files.pop(path)

    async def rmdir(self, path: str) -> None:
        self.dirs.remove(path)

    async def readdir(self, path: str) -> list[object]:
        import stat as stat_mod
        from types import SimpleNamespace

        prefix = path.rstrip("/") + "/"
        entries: list[object] = [
            SimpleNamespace(filename=".", attrs=SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)),
            SimpleNamespace(filename="..", attrs=SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)),
        ]
        for fpath, data in self.files.items():
            if fpath.startswith(prefix) and "/" not in fpath[len(prefix):]:
                entries.append(
                    SimpleNamespace(
                        filename=fpath[len(prefix):],
                        attrs=SimpleNamespace(permissions=stat_mod.S_IFREG | 0o644, size=len(data)),
                    )
                )
        return entries


async def test_ssh_target_sftp_crud_and_atomic_write(monkeypatch: pytest.MonkeyPatch) -> None:
    ssh = SSHTarget("test", "/workspace")
    fake_sftp = _MemorySFTP()
    monkeypatch.setattr(ssh, "_sftp", AsyncMock(return_value=fake_sftp))

    big_payload = b"A" * 60_000
    await ssh.write_bytes("native/large.m", big_payload)
    assert "/workspace/native" in fake_sftp.dirs
    assert fake_sftp.renames and ".nttmp." in fake_sftp.renames[0][0]
    assert fake_sftp.renames[0][1] == "/workspace/native/large.m"
    assert await ssh.read_bytes("native/large.m") == big_payload
    assert await ssh.read_bytes("native/large.m", max_bytes=16) == b"A" * 16

    st = await ssh.stat("native/large.m")
    assert st.exists and st.is_file and st.size == 60_000
    assert not (await ssh.stat("native/missing.m")).exists

    listing = await ssh.list_dir("native")
    assert len(listing) == 1 and listing[0].path == "/workspace/native/large.m" and listing[0].size == 60_000

    await ssh.move_path("native/large.m", "native/renamed.m")
    assert not (await ssh.stat("native/large.m")).exists
    await ssh.delete_path("native/renamed.m")
    assert not (await ssh.stat("native/renamed.m")).exists
    with pytest.raises(FileNotFoundError):
        await ssh.read_bytes("native/renamed.m")


class _LocalBackedSFTPFile:
    def __init__(self, path: Path) -> None:
        self._path = path

    async def __aenter__(self) -> _LocalBackedSFTPFile:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def read(self, size: int | None = None) -> bytes:
        data = self._path.read_bytes()
        return data[:size] if size is not None else data


class _LocalBackedSFTP:
    """Maps /workspace POSIX paths onto a local tmp_path directory to test native SFTP glob & grep."""

    def __init__(self, root: Path, workspace: str = "/workspace") -> None:
        self._root = root
        self._ws = PurePosixPath(workspace)
        self.calls = 0

    def _to_local(self, remote: str) -> Path:
        rel = PurePosixPath(remote).relative_to(self._ws)
        return self._root if rel == PurePosixPath(".") else self._root / Path(*rel.parts)

    def open(self, path: str, mode: str, *, encoding: str | None = None) -> _LocalBackedSFTPFile:
        assert encoding is None and "r" in mode
        self.calls += 1
        return _LocalBackedSFTPFile(self._to_local(path))

    async def lstat(self, path: str) -> object:
        from types import SimpleNamespace

        import asyncssh

        self.calls += 1
        local = self._to_local(path)
        try:
            st = local.lstat()
        except FileNotFoundError as exc:
            raise asyncssh.SFTPNoSuchFile(path) from exc
        return SimpleNamespace(permissions=st.st_mode, size=st.st_size)

    async def readdir(self, path: str) -> list[object]:
        import stat as stat_mod
        from types import SimpleNamespace

        import asyncssh

        self.calls += 1
        local = self._to_local(path)
        if not local.exists():
            raise asyncssh.SFTPNoSuchFile(path)
        entries: list[object] = [
            SimpleNamespace(filename=".", attrs=SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)),
            SimpleNamespace(filename="..", attrs=SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)),
        ]
        with os.scandir(local) as it:
            for entry in it:
                st = entry.stat(follow_symlinks=False)
                entries.append(
                    SimpleNamespace(
                        filename=entry.name,
                        attrs=SimpleNamespace(permissions=st.st_mode, size=st.st_size),
                    )
                )
        return entries


def _glob_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> tuple[LocalTarget, SSHTarget, _LocalBackedSFTP, AsyncMock]:
    ssh = SSHTarget("test", "/workspace")
    fake_sftp = _LocalBackedSFTP(tmp_path)
    shell_exec = AsyncMock(side_effect=AssertionError("native SFTP glob must not invoke shell/python3"))
    monkeypatch.setattr(ssh, "_sftp", AsyncMock(return_value=fake_sftp))
    monkeypatch.setattr(ssh, "_ssh_exec", shell_exec)
    return LocalTarget(tmp_path), ssh, fake_sftp, shell_exec


async def test_target_glob_pathnames_and_braces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    deep = "src/" + "d/" * 10 + "last.py"
    quoted = "quoted ' $; root"
    odd_name = "name\nwith newline.txt" if os.name != "nt" else "name with space.txt"
    for name in ("src/a.py", "src/a.md", "src/lib/b.py", "src/lib/B.PY", "else/src/c.py", deep,
                 "x/a.json", "x/{label}.txt", "src/.hidden.py", f"{quoted}/{odd_name}"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    local, ssh, fake_sftp, shell_exec = _glob_targets(tmp_path, monkeypatch)
    cases = [
        ("src/*.py", ".", ["src/.hidden.py", "src/a.py"]),
        ("src/**/*.py", ".", ["src/.hidden.py", "src/a.py", deep, "src/lib/b.py"]),
        ("*.py", ".", ["else/src/c.py", "src/.hidden.py", "src/a.py", deep, "src/lib/b.py"]),
        ("./*.py", "src", ["src/.hidden.py", "src/a.py"]),
        ("{src/a.{py,md,py},x/*.json}", ".", ["src/a.md", "src/a.py", "x/a.json"]),
        ("{a.py,lib/[bB].py}", "src", ["src/a.py", "src/lib/b.py"]),
        ("x/[{}]label[}].txt", ".", ["x/{label}.txt"]),
        ("*.txt", quoted, [f"{quoted}/{odd_name}"]),
        ("src/l?b", ".", ["src/lib"]),
        ("nonexistent/*", ".", []),
    ]
    for pattern, root, expected in cases:
        before = fake_sftp.calls
        assert await local.glob(pattern, root=root) == expected
        assert await ssh.glob(pattern, root=root) == expected
        assert fake_sftp.calls > before
    shell_exec.assert_not_awaited()


async def test_target_glob_rejects_unsafe_patterns_and_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    local, ssh, fake_sftp, shell_exec = _glob_targets(tmp_path, monkeypatch)
    for target in (local, ssh):
        for pattern in ("/etc/*", "{*.py,../*}", "src/../*.py", "C:*.py", "bad\x00name", "{a,b}" * 9):
            with pytest.raises(ValueError):
                await target.glob(pattern)
        with pytest.raises(SandboxViolationError):
            await target.glob("*", root="..")
    assert fake_sftp.calls == 0
    shell_exec.assert_not_awaited()


async def test_target_glob_skips_symlinks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").touch()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "safe.txt").touch()
    try:
        (workspace / "escape").symlink_to(outside, target_is_directory=True)
        (workspace / "alias.txt").symlink_to(workspace / "safe.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable")
    local, ssh, fake_sftp, shell_exec = _glob_targets(workspace, monkeypatch)
    for target in (local, ssh):
        assert await target.glob("*") == ["safe.txt"]
        with pytest.raises(SandboxViolationError):
            await target.glob("*", root="escape")
    assert fake_sftp.calls > 0
    shell_exec.assert_not_awaited()


async def test_remote_grep_rg_json_fast_path_and_sftp_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from nanotask.platform.grep import grep_target

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("alpha\nneedle = 42\nomega\n", encoding="utf-8")
    (tmp_path / "src" / "bin.dat").write_bytes(b"\x00needle\x01")

    ssh = SSHTarget("test", "/workspace")
    fake_sftp = _LocalBackedSFTP(tmp_path)
    monkeypatch.setattr(ssh, "_sftp", AsyncMock(return_value=fake_sftp))

    # 1. Fast path: remote rg --json succeeds
    rg_event = json.dumps({
        "type": "match",
        "data": {
            "path": {"text": "./src/app.py"},
            "lines": {"text": "needle = 42\n"},
            "line_number": 2,
        },
    })
    rg_exec = AsyncMock(return_value=CommandResult(0, rg_event + "\n", ""))
    monkeypatch.setattr(ssh, "exec_command", rg_exec)
    out_rg = await grep_target(ssh, "needle", "*.py")
    assert out_rg == "src/app.py:2:needle = 42"
    assert rg_exec.call_args.args[0][0] == "rg"
    assert "--json" in rg_exec.call_args.args[0]

    # 2. Fallback path: remote host has neither rg nor posix grep -> pure SFTP streaming search
    no_rg = AsyncMock(return_value=CommandResult(127, "", "rg: not found"))
    monkeypatch.setattr(ssh, "exec_command", no_rg)
    out_sftp = await grep_target(ssh, "needle", "*.py")
    assert out_sftp == "src/app.py:2:needle = 42"
    # Binary files with NUL bytes are skipped even under '*'
    assert "bin.dat" not in await grep_target(ssh, "needle", "*")

    # 3. POSIX grep fast path when rg is missing
    async def rg_missing_then_grep(cmd: object, **_kwargs: object) -> CommandResult:
        if isinstance(cmd, list) and cmd[0] == "rg":
            return CommandResult(127, "", "rg: not found")
        assert isinstance(cmd, str) and "grep" in cmd
        return CommandResult(0, "./src/app.py:2:needle = 42\n", "")

    monkeypatch.setattr(ssh, "exec_command", rg_missing_then_grep)
    assert await grep_target(ssh, "needle", "*.py") == "src/app.py:2:needle = 42"

    # 4. Timeout on remote grep raises TimeoutError instead of falling through to unbounded SFTP crawl
    async def rg_missing_then_timeout(cmd: object, **_kwargs: object) -> CommandResult:
        if isinstance(cmd, list) and cmd[0] == "rg":
            return CommandResult(127, "", "rg: not found")
        return CommandResult(-1, "", "timed out", timed_out=True)

    monkeypatch.setattr(ssh, "exec_command", rg_missing_then_timeout)
    with pytest.raises(TimeoutError, match="narrow 'path'"):
        await grep_target(ssh, "needle", "*.py")


def _pid_is_alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return bool(code.value == 259)  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
