"""ExecutionTarget implementations: LocalTarget and Agentless SSHTarget."""

from __future__ import annotations

import asyncio
import contextlib
import os
import shlex
import shutil
import stat
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from uuid import uuid4
from weakref import WeakValueDictionary

import asyncssh

from nanotask.core import ExecutionTarget, ToolContext
from nanotask.core.cancellation import CancellationToken, RunCancelledError, cancellation_slot
from nanotask.core.protocols import CommandResult, FileStat
from nanotask.platform.encoding import decode_output, decode_stream_chunk
from nanotask.platform.globbing import glob_patterns, glob_walk, sftp_glob_walk, sftp_rmtree
from nanotask.platform.process import run_command
from nanotask.platform.sandbox import PathSandbox, SandboxViolationError
from nanotask.platform.ssh import SSHEndpoint, get_ssh_pool

_SSH_CONCURRENCY = 3
_SSH_SLOTS: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, str, int | None], asyncio.Semaphore]
_SSH_SLOTS = WeakValueDictionary()


class LocalTarget:
    """Sandboxed local filesystem & process-tree ExecutionTarget."""

    def __init__(
        self,
        workspace: str | Path,
        *,
        name: str = "local",
        allow_outside_read: bool = False,
        extra_read_roots: Sequence[str | Path] = (),
        scope_prefix: Path | None = None,
    ) -> None:
        self.name = name
        self.sandbox = PathSandbox(
            workspace,
            allow_outside_read=allow_outside_read,
            extra_read_roots=extra_read_roots,
            scope_prefix=scope_prefix,
        )
        self.workspace = str(self.sandbox.root)

    def scoped(self, rel_subdir: str) -> LocalTarget:
        """Derive a strictly contained workspace with repository-relative paths."""
        prefix = Path(rel_subdir)
        if prefix.anchor or ".." in prefix.parts:
            raise SandboxViolationError(f"invalid scope: {rel_subdir}")
        root = self.sandbox.resolve(prefix, write=True, must_exist=True)
        if root == self.sandbox.root or not root.is_dir():
            raise SandboxViolationError(f"scope must be a subdirectory: {rel_subdir}")
        return LocalTarget(root, name=self.name, scope_prefix=prefix)

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        target = self.sandbox.resolve(path, write=False, must_exist=True)

        def _read() -> bytes:
            with target.open("rb") as fh:
                return fh.read(max_bytes) if max_bytes is not None else fh.read()

        return await asyncio.to_thread(_read)

    async def validate_write_path(self, path: str) -> str:
        """Validate a prospective write without modifying disk."""
        if os.name == "nt" and any(
            part not in {".", ".."} and (":" in part or part.endswith((" ", ".")))
            for part in Path(path).parts if part != Path(path).anchor
        ):
            raise SandboxViolationError(f"ambiguous Windows path: {path}")
        resolved = self.sandbox.resolve(path, write=True)
        for parent in resolved.parents:
            if parent.exists() and not parent.is_dir():
                raise NotADirectoryError(str(parent))
        return os.path.normcase(resolved).replace(os.sep, "/")

    async def write_bytes(self, path: str, data: bytes) -> None:
        target = self.sandbox.resolve(path, write=True, must_exist=False)

        def _write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

        await asyncio.to_thread(_write)

    async def mkdir(self, path: str) -> None:
        target = self.sandbox.resolve(path, write=True, must_exist=False)
        await asyncio.to_thread(target.mkdir, parents=True, exist_ok=True)

    async def delete_tree(self, path: str) -> None:
        target = self.sandbox.resolve(path, write=True, must_exist=True)
        if target == self.sandbox.root:
            raise SandboxViolationError("cannot delete workspace root")

        def _delete_tree() -> None:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            else:
                target.unlink()

        await asyncio.to_thread(_delete_tree)

    async def delete_path(self, path: str) -> None:
        target = self.sandbox.resolve(path, write=True, must_exist=True)

        def _delete() -> None:
            if target.is_dir():
                target.rmdir()
            else:
                target.unlink()

        await asyncio.to_thread(_delete)

    async def move_path(self, src: str, dst: str) -> None:
        src_p = self.sandbox.resolve(src, write=True, must_exist=True)
        dst_p = self.sandbox.resolve(dst, write=True, must_exist=False)

        def _move() -> None:
            dst_p.parent.mkdir(parents=True, exist_ok=True)
            src_p.replace(dst_p)

        await asyncio.to_thread(_move)

    async def stat(self, path: str) -> FileStat:
        resolved = self.sandbox.resolve(path, write=False, must_exist=False)
        disp = self.sandbox.display_path(resolved)

        def _stat() -> FileStat:
            if not resolved.exists():
                return FileStat(path=disp, exists=False, is_dir=False, is_file=False, size=0)
            st = resolved.stat()
            return FileStat(
                path=disp,
                exists=True,
                is_dir=resolved.is_dir(),
                is_file=resolved.is_file(),
                size=st.st_size if resolved.is_file() else 0,
            )

        return await asyncio.to_thread(_stat)

    async def list_dir(self, path: str = ".") -> list[FileStat]:
        resolved = self.sandbox.resolve(path, write=False, must_exist=True)

        def _list() -> list[FileStat]:
            entries: list[FileStat] = []
            for child in sorted(resolved.iterdir(), key=lambda p: p.name.casefold()):
                is_file = child.is_file()
                entries.append(
                    FileStat(
                        path=self.sandbox.display_path(child),
                        exists=True,
                        is_dir=child.is_dir(),
                        is_file=is_file,
                        size=child.stat().st_size if is_file else 0,
                    )
                )
            return entries

        return await asyncio.to_thread(_list)

    async def glob(self, pattern: str, *, root: str = ".") -> list[str]:
        patterns = glob_patterns(pattern)
        base = self.sandbox.resolve(root, write=False, must_exist=True)
        return await asyncio.to_thread(glob_walk, base, self.sandbox.root, patterns)

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> CommandResult:
        resolved_cwd = self.sandbox.resolve(cwd, write=False, must_exist=True)
        return await run_command(
            command, cwd=resolved_cwd, timeout=timeout, env=env, cancel=cancel, on_output=on_output
        )

    async def close(self) -> None:
        return None


def active_worktree_target(target: ExecutionTarget, ctx: ToolContext | None) -> ExecutionTarget:
    if not isinstance(target, LocalTarget) or ctx is None:
        return target
    binding = ctx.state.pack_data.get("active_worktree")
    if binding is None:
        return target
    scoped = target.scoped(binding["rel_path"])
    if Path(scoped.workspace) != Path(binding["path"]):
        raise SandboxViolationError("active worktree path changed; reactivate the worktree")
    return scoped


def workspace_path(target: ExecutionTarget, path: str) -> str:
    """Strip an active scope's redundant prefix from tool arguments and labels."""
    if isinstance(target, LocalTarget) and target.sandbox.scope_prefix is not None:
        return target.sandbox.display_path(target.sandbox.resolve(path))
    return path


def _map_sftp_error(exc: asyncssh.SFTPError, remote: str, op: str) -> OSError:
    msg = f"remote {op} failed ({remote}): {exc}"
    if isinstance(exc, asyncssh.SFTPNoSuchFile):
        return FileNotFoundError(msg)
    if isinstance(exc, asyncssh.SFTPPermissionDenied):
        return PermissionError(msg)
    return OSError(msg)


async def _sftp_makedirs(sftp: asyncssh.SFTPClient, directory: str) -> None:
    norm = _normalize_posix(PurePosixPath(directory))
    if norm == "/":
        return
    try:
        attrs = await sftp.stat(norm)
        if attrs.permissions is not None and stat.S_ISDIR(attrs.permissions):
            return
        raise NotADirectoryError(norm)
    except asyncssh.SFTPNoSuchFile:
        pass
    current = ""
    for part in PurePosixPath(norm).parts[1:]:
        current = f"{current}/{part}"
        try:
            await sftp.mkdir(current)
        except asyncssh.SFTPFileAlreadyExists:
            continue
        except asyncssh.SFTPError:
            attrs = await sftp.stat(current)
            if attrs.permissions is None or not stat.S_ISDIR(attrs.permissions):
                raise


async def _sftp_replace(sftp: asyncssh.SFTPClient, src: str, dst: str) -> None:
    try:
        await sftp.posix_rename(src, dst)
    except asyncssh.SFTPOpUnsupported:
        with contextlib.suppress(asyncssh.SFTPNoSuchFile):
            await sftp.remove(dst)
        await sftp.rename(src, dst)


class SSHTarget:
    """Mode B agentless ExecutionTarget over native asyncssh (SFTP + multiplexed SSH channels)."""

    def __init__(
        self,
        host: str,
        workspace: str,
        *,
        port: int | None = None,
        identity_file: str | None = None,
        password: str | None = None,
        allow_outside_read: bool = False,
        allow_outside_write: bool = False,
    ) -> None:
        if not workspace.startswith("/"):
            raise ValueError("SSHTarget workspace must be an absolute POSIX path")
        self.host = host
        self.name = f"ssh://{host}"
        self.workspace = str(PurePosixPath(workspace))
        self.port = port
        self.identity_file = identity_file
        self.password = password or None
        self.allow_outside_read = allow_outside_read
        self.allow_outside_write = allow_outside_write

    @property
    def endpoint(self) -> SSHEndpoint:
        return SSHEndpoint(
            host=self.host,
            port=self.port,
            identity_file=self.identity_file,
            password=self.password,
        )

    async def _sftp(self) -> asyncssh.SFTPClient:
        return await get_ssh_pool().acquire_sftp(self.endpoint)

    async def open_sftp(self) -> asyncssh.SFTPClient:
        """Return the pooled SFTP client for this SSH endpoint."""
        return await self._sftp()

    def resolve_remote_path(self, path: str = ".", *, write: bool = False) -> str:
        if "\x00" in path:
            raise SandboxViolationError("remote path contains NUL byte")
        raw = PurePosixPath(path)
        combined = raw if raw.is_absolute() else PurePosixPath(self.workspace) / raw
        normalized = _normalize_posix(combined)
        inside = normalized == self.workspace or normalized.startswith(f"{self.workspace.rstrip('/')}/")
        if not inside:
            if write and not self.allow_outside_write:
                raise SandboxViolationError(f"remote path escapes workspace: {path}")
            if not write and not self.allow_outside_read:
                raise SandboxViolationError(f"remote path escapes workspace: {path}")
        if write and inside:
            rel = normalized.removeprefix(self.workspace).lstrip("/")
            if any(part.casefold() == ".git" for part in PurePosixPath(rel).parts):
                raise SandboxViolationError("writes inside .git are forbidden")
        return normalized

    async def validate_workspace_path(self, path: str, *, write: bool = False) -> str:
        """Check containment and reject remote symlinks below the workspace root via SFTP lstat."""
        remote = self.resolve_remote_path(path, write=write)
        root = PurePosixPath(self.workspace)
        requested = PurePosixPath(remote)
        if not requested.is_relative_to(root):
            raise SandboxViolationError(f"path escapes workspace: {path}")
        sftp = await self._sftp()
        for entry in (requested, *requested.parents):
            if entry == root:
                break
            try:
                attrs = await sftp.lstat(str(entry))
            except asyncssh.SFTPNoSuchFile:
                continue
            except asyncssh.SFTPError as exc:
                raise SandboxViolationError(f"cannot validate remote path: {path}") from exc
            mode = attrs.permissions or 0
            if stat.S_ISLNK(mode):
                raise SandboxViolationError(f"cannot validate remote path: {path}")
            if entry != requested and not stat.S_ISDIR(mode):
                raise SandboxViolationError(f"cannot validate remote path: {path}")
        return remote

    async def validate_write_path(self, path: str) -> str:
        return await self.validate_workspace_path(path, write=True)

    async def _run_remote_process(
        self,
        remote_cmd: str,
        *,
        timeout: float = 60.0,
        cancel: CancellationToken | None = None,
        stdin_data: bytes | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> CommandResult:
        if cancel is not None:
            cancel.raise_if_cancelled()
        pool = get_ssh_pool()
        conn = await pool.acquire_connection(self.endpoint, connect_timeout=min(timeout, 10.0))
        try:
            proc: asyncssh.SSHClientProcess[bytes] = await conn.create_process(
                remote_cmd, encoding=None
            )
        except (asyncssh.DisconnectError, asyncssh.ConnectionLost, asyncssh.ChannelOpenError):
            await pool.invalidate(self.endpoint)
            raise

        try:
            if cancel is not None and cancel.is_cancelled:
                _kill_ssh_process(proc)
                raise RunCancelledError(cancel.reason or "remote command cancelled")
            if stdin_data is not None:
                proc.stdin.write(stdin_data)
            proc.stdin.write_eof()

            async def _collect() -> tuple[bytes, bytes, int]:
                if on_output is None:
                    out_b, err_b = await asyncio.gather(proc.stdout.read(), proc.stderr.read())
                else:
                    out_b, err_b = await asyncio.gather(
                        _drain_ssh_stream(proc.stdout, on_output),
                        _drain_ssh_stream(proc.stderr, on_output),
                    )
                await proc.wait()
                code = proc.returncode if proc.returncode is not None else -1
                return out_b, err_b, code

            collect_task = asyncio.create_task(_collect())
            cancel_task = asyncio.create_task(cancel.wait()) if cancel is not None else None
            wait_set: set[asyncio.Task[object]] = {collect_task}
            if cancel_task is not None:
                wait_set.add(cancel_task)
            try:
                done, _ = await asyncio.wait(
                    wait_set, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                if cancel_task is not None:
                    cancel_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await cancel_task

            if not done:
                collect_task.cancel()
                _kill_ssh_process(proc)
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await collect_task
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait_closed(), timeout=1.0)
                return CommandResult(exit_code=-1, stdout="", stderr="", timed_out=True)
            if cancel is not None and cancel.is_cancelled:
                collect_task.cancel()
                _kill_ssh_process(proc)
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await collect_task
                raise RunCancelledError(cancel.reason or "remote command cancelled")
            out_bytes, err_bytes, exit_code = await collect_task
            return CommandResult(
                exit_code=exit_code,
                stdout=decode_output(out_bytes),
                stderr=decode_output(err_bytes),
                timed_out=False,
            )
        finally:
            with contextlib.suppress(Exception):
                proc.close()

    async def _ssh_exec(
        self,
        remote_cmd: str,
        *,
        timeout: float = 60.0,
        cancel: CancellationToken | None = None,
        stdin_data: bytes | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> CommandResult:
        # Workspace-specific targets still share one connection budget per SSH endpoint.
        key = (asyncio.get_running_loop(), self.host.rsplit("@", 1)[-1].casefold(), self.port)
        slots = _SSH_SLOTS.get(key)
        if slots is None:
            slots = _SSH_SLOTS[key] = asyncio.Semaphore(_SSH_CONCURRENCY)
        async with cancellation_slot(slots, cancel):
            return await self._run_remote_process(
                remote_cmd,
                timeout=timeout,
                cancel=cancel,
                stdin_data=stdin_data,
                on_output=on_output,
            )

    async def probe(self, *, timeout: float = 10.0) -> tuple[bool, str, str, str]:
        """Verify SSH reachability and detect remote home directory + OS string."""
        try:
            res = await self._ssh_exec("echo __NT_OK__ && pwd && uname -srm", timeout=timeout)
        except (asyncssh.Error, OSError, TimeoutError) as exc:
            return False, self.workspace, "", str(exc).strip()[:240]
        lines = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        if res.exit_code == 0 and "__NT_OK__" in lines:
            idx = lines.index("__NT_OK__")
            tail = lines[idx + 1 :]
            home_dir = next((ln for ln in tail if ln.startswith("/")), self.workspace)
            os_info = next((ln for ln in tail if ln != home_dir), "")
            return True, home_dir, os_info, ""
        err = (res.stderr or res.stdout or f"exit_code={res.exit_code}").strip()[:240]
        return False, self.workspace, "", err

    async def read_bytes(self, path: str, *, max_bytes: int | None = None) -> bytes:
        remote = self.resolve_remote_path(path, write=False)
        sftp = await self._sftp()
        try:
            async with sftp.open(remote, "rb", encoding=None) as fh:
                data: bytes | str = await fh.read(max_bytes) if max_bytes is not None else await fh.read()
            return data if isinstance(data, bytes) else data.encode("utf-8")
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "read") from exc

    async def write_bytes(self, path: str, data: bytes) -> None:
        remote = self.resolve_remote_path(path, write=True)
        parent = str(PurePosixPath(remote).parent)
        tmp_remote = f"{remote}.nttmp.{uuid4().hex[:8]}"
        sftp = await self._sftp()
        try:
            await _sftp_makedirs(sftp, parent)
            async with sftp.open(tmp_remote, "wb", encoding=None) as fh:
                await fh.write(data)
            await _sftp_replace(sftp, tmp_remote, remote)
        except asyncssh.SFTPError as exc:
            with contextlib.suppress(Exception):
                await sftp.remove(tmp_remote)
            raise _map_sftp_error(exc, remote, "write") from exc
        except Exception:
            with contextlib.suppress(Exception):
                await sftp.remove(tmp_remote)
            raise

    async def mkdir(self, path: str) -> None:
        remote = await self.validate_write_path(path)
        sftp = await self._sftp()
        try:
            await _sftp_makedirs(sftp, remote)
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "mkdir") from exc

    async def delete_tree(self, path: str) -> None:
        remote = await self.validate_write_path(path)
        if remote == self.workspace:
            raise SandboxViolationError("cannot delete workspace root")
        sftp = await self._sftp()
        try:
            await sftp_rmtree(sftp, remote)
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "delete_tree") from exc

    async def delete_path(self, path: str) -> None:
        remote = self.resolve_remote_path(path, write=True)
        sftp = await self._sftp()
        try:
            attrs = await sftp.lstat(remote)
            if attrs.permissions is not None and stat.S_ISDIR(attrs.permissions):
                await sftp.rmdir(remote)
            else:
                await sftp.remove(remote)
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "delete") from exc

    async def move_path(self, src: str, dst: str) -> None:
        r_src = self.resolve_remote_path(src, write=True)
        r_dst = self.resolve_remote_path(dst, write=True)
        parent = str(PurePosixPath(r_dst).parent)
        sftp = await self._sftp()
        try:
            await _sftp_makedirs(sftp, parent)
            await _sftp_replace(sftp, r_src, r_dst)
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, r_dst, "move") from exc

    async def stat(self, path: str) -> FileStat:
        remote = self.resolve_remote_path(path, write=False)
        sftp = await self._sftp()
        try:
            attrs = await sftp.stat(remote)
        except asyncssh.SFTPNoSuchFile:
            return FileStat(path=remote, exists=False, is_dir=False, is_file=False, size=0)
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "stat") from exc
        mode = attrs.permissions or 0
        is_dir = stat.S_ISDIR(mode)
        is_file = stat.S_ISREG(mode)
        size = int(attrs.size or 0) if is_file else 0
        return FileStat(path=remote, exists=True, is_dir=is_dir, is_file=is_file, size=size)

    async def list_dir(self, path: str = ".") -> list[FileStat]:
        remote = self.resolve_remote_path(path, write=False)
        sftp = await self._sftp()
        try:
            raw_entries = await sftp.readdir(remote)
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "list_dir") from exc
        items: list[FileStat] = []
        base = remote.rstrip("/")
        for entry in sorted(raw_entries, key=lambda item: str(item.filename).casefold()):
            name = str(entry.filename)
            if name in {".", "..", ""}:
                continue
            full = f"{base}/{name}"
            attrs = entry.attrs
            mode = attrs.permissions or 0
            if stat.S_ISLNK(mode):
                with contextlib.suppress(asyncssh.SFTPError):
                    attrs = await sftp.stat(full)
                    mode = attrs.permissions or 0
            is_dir = stat.S_ISDIR(mode)
            is_file = stat.S_ISREG(mode)
            size = int(attrs.size or 0) if is_file else 0
            items.append(FileStat(path=full, exists=True, is_dir=is_dir, is_file=is_file, size=size))
        return items

    async def glob(self, pattern: str, *, root: str = ".") -> list[str]:
        patterns = glob_patterns(pattern)
        remote = self.resolve_remote_path(root, write=False)
        sftp = await self._sftp()
        await self._check_glob_root(sftp, remote, root_label=root)
        if not patterns:
            return []
        try:
            rel_prefix = PurePosixPath(remote).relative_to(PurePosixPath(self.workspace))
            prefix = "" if rel_prefix == PurePosixPath(".") else rel_prefix.as_posix()
        except ValueError:
            prefix = remote.rstrip("/")
        return await sftp_glob_walk(sftp, remote, prefix, patterns)

    async def _check_glob_root(
        self, sftp: asyncssh.SFTPClient, remote: str, *, root_label: str,
    ) -> None:
        ws = PurePosixPath(self.workspace)
        target_path = PurePosixPath(remote)
        if target_path.is_relative_to(ws):
            rel = target_path.relative_to(ws)
            current = ws
            for part in rel.parts:
                current = current / part
                try:
                    attrs = await sftp.lstat(current.as_posix())
                except asyncssh.SFTPNoSuchFile as exc:
                    raise FileNotFoundError(remote) from exc
                except asyncssh.SFTPError as exc:
                    raise _map_sftp_error(exc, current.as_posix(), "glob") from exc
                if stat.S_ISLNK(attrs.permissions or 0):
                    raise SandboxViolationError(f"remote glob root escapes workspace: {root_label}")
        try:
            root_attrs = await sftp.lstat(remote)
        except asyncssh.SFTPNoSuchFile as exc:
            raise FileNotFoundError(remote) from exc
        except asyncssh.SFTPError as exc:
            raise _map_sftp_error(exc, remote, "glob") from exc
        mode = root_attrs.permissions or 0
        if stat.S_ISLNK(mode):
            raise SandboxViolationError(f"remote glob root escapes workspace: {root_label}")
        if not stat.S_ISDIR(mode):
            raise NotADirectoryError(remote)

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
        on_output: Callable[[str], None] | None = None,
    ) -> CommandResult:
        remote_cwd = self.resolve_remote_path(cwd, write=False)
        cmd_str = command if isinstance(command, str) else shlex.join(command)
        env_prefix = ""
        if env:
            env_prefix = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + " "
        full = f"cd {shlex.quote(remote_cwd)} && {env_prefix}{cmd_str}"
        return await self._ssh_exec(
            "sh -s",
            timeout=timeout,
            cancel=cancel,
            stdin_data=(full + "\n").encode("utf-8"),
            on_output=on_output,
        )

    async def close(self) -> None:
        return None


def _kill_ssh_process(proc: asyncssh.SSHClientProcess[bytes]) -> None:
    with contextlib.suppress(Exception):
        proc.terminate()
    with contextlib.suppress(Exception):
        proc.kill()
    with contextlib.suppress(Exception):
        proc.close()


async def _drain_ssh_stream(
    reader: asyncssh.SSHReader[bytes], on_output: Callable[[str], None]
) -> bytes:
    raw = bytearray()
    pending = b""
    encoding: str | None = None
    while True:
        chunk = await reader.read(4096)
        if not chunk:
            break
        raw.extend(chunk)
        pending += chunk
        text, consumed, encoding = decode_stream_chunk(pending, final=False, encoding=encoding)
        pending = pending[consumed:]
        if text:
            on_output(text)
    if pending:
        text, _, _ = decode_stream_chunk(pending, final=True, encoding=encoding)
        if text:
            on_output(text)
    return bytes(raw)


def _normalize_posix(path: PurePosixPath) -> str:
    parts: list[str] = []
    for part in path.parts:
        if part in {"/", ""}:
            continue
        if part == ".":
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/" + "/".join(parts)
