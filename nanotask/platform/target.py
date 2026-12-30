"""ExecutionTarget implementations: LocalTarget and Agentless SSHTarget."""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import inspect
import json
import os
import re
import shlex
import stat
import sys
from collections.abc import Mapping, Sequence
from functools import cache
from pathlib import Path, PurePosixPath
from uuid import uuid4
from weakref import WeakValueDictionary

import asyncssh

from nanotask.core import ExecutionTarget, ToolContext
from nanotask.core.cancellation import CancellationToken, RunCancelledError, cancellation_slot
from nanotask.core.protocols import CommandResult, FileStat
from nanotask.platform.encoding import decode_output
from nanotask.platform.process import run_command
from nanotask.platform.sandbox import PathSandbox, SandboxViolationError
from nanotask.platform.ssh import SSHEndpoint, get_ssh_pool

_SSH_CONCURRENCY = 3
_SSH_SLOTS: WeakValueDictionary[tuple[asyncio.AbstractEventLoop, str, int | None], asyncio.Semaphore]
_SSH_SLOTS = WeakValueDictionary()


def _glob_brace_group(pattern: str) -> tuple[int, int, list[int]] | None:
    stack: list[tuple[int, list[int]]] = []
    group = None
    # Treat a glob character class as opaque; its braces and commas are literal.
    for token in re.finditer(r"\[!?\]?[^\]]*\]|[{},]", pattern):
        char = token.group()
        if char == "{":
            stack.append((token.start(), []))
        elif char == "," and stack:
            stack[-1][1].append(token.start())
        elif char == "}" and stack:
            start, commas = stack.pop()
            if commas and (group is None or start < group[0]):
                group = (start, token.start(), commas)
    return group


def _glob_patterns(pattern: str) -> set[tuple[str, ...]]:
    if "\x00" in pattern or len(pattern) > 4096:
        raise ValueError("glob pattern contains NUL or exceeds 4096 characters")
    pending = [pattern]
    expanded = 1
    paths: set[tuple[str, ...]] = set()
    while pending:
        branch = pending.pop()
        group = _glob_brace_group(branch)
        if group is not None:
            start, end, commas = group
            expanded += len(commas)
            if expanded > 256:
                raise ValueError("glob brace expansion exceeds 256 alternatives")
            cuts = [start, *commas, end]
            pending.extend(
                branch[:start] + branch[a + 1:b] + branch[end + 1:]
                for a, b in zip(cuts, cuts[1:])  # noqa: B905 - shipped to remote Python 3.8+/3.9 hosts
            )
            continue
        if branch.startswith(("/", "\\")) or re.match(r"^[a-zA-Z]:", branch) or ".." in branch.split("/"):
            raise ValueError("glob pattern must be relative to its root and cannot contain '..' components")
        parts = tuple(part for part in branch.split("/") if part not in {"", "."})
        if parts:
            paths.add(parts if "/" in branch else ("**", *parts))
    return paths


def _glob_step(states: set[tuple[str, ...]], name: str) -> set[tuple[str, ...]]:
    next_states = set()
    for state in states:
        while state and state[0] == "**":
            next_states.add(state)  # Consume one component and keep recursing.
            state = state[1:]  # Or consume zero components.
        if state and fnmatch.fnmatchcase(name, state[0]):
            next_states.add(state[1:])
    return next_states


def _glob_walk(base: Path, workspace: Path, patterns: set[tuple[str, ...]]) -> list[str]:
    """Walk a canonical root without following or returning symlinks or junctions."""
    if not base.is_dir():
        raise NotADirectoryError(str(base))
    try:
        prefix = base.relative_to(workspace)
    except ValueError:
        prefix = base  # Explicitly permitted outside root: return absolute paths.
    pending = [(base, prefix, patterns)] if patterns else []
    matches = set()
    while pending:
        directory, rel, states = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                next_states = _glob_step(states, entry.name)
                if not next_states:
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue  # Entry disappeared since scandir.
                if stat.S_ISLNK(info.st_mode) or (
                    sys.platform == "win32"
                    and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    continue
                path = rel / entry.name
                if any(all(part == "**" for part in tail) for tail in next_states):
                    matches.add(path.as_posix())
                if stat.S_ISDIR(info.st_mode) and any(next_states):
                    pending.append((directory / entry.name, path, next_states))
    return sorted(matches)


@cache
def _ssh_glob_script() -> str:
    # Ship the same traversal and matcher, not a second implementation requiring NanoTask on the host.
    return (
        "from __future__ import annotations\n"
        "import fnmatch, json, os, re, stat, sys\nfrom pathlib import Path\n"
        + "\n".join(inspect.getsource(function) for function in (
            _glob_brace_group, _glob_patterns, _glob_step, _glob_walk,
        ))
        + """
root, workspace, outside, pattern = json.loads(sys.argv[1])
try:
    workspace = Path(workspace).resolve()
    base = Path(root).resolve(strict=True)
except FileNotFoundError:
    sys.exit(40)
if not outside and base != workspace and workspace not in base.parents:
    sys.exit(41)
if not base.is_dir():
    sys.exit(42)
print(json.dumps(_glob_walk(base, workspace, _glob_patterns(pattern))))
"""
    )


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
        patterns = _glob_patterns(pattern)
        base = self.sandbox.resolve(root, write=False, must_exist=True)
        return await asyncio.to_thread(_glob_walk, base, self.sandbox.root, patterns)

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
    ) -> CommandResult:
        resolved_cwd = self.sandbox.resolve(cwd, write=False, must_exist=True)
        return await run_command(command, cwd=resolved_cwd, timeout=timeout, env=env, cancel=cancel)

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
                out_b, err_b = await asyncio.gather(proc.stdout.read(), proc.stderr.read())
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
    ) -> CommandResult:
        # Workspace-specific targets still share one connection budget per SSH endpoint.
        key = (asyncio.get_running_loop(), self.host.rsplit("@", 1)[-1].casefold(), self.port)
        slots = _SSH_SLOTS.get(key)
        if slots is None:
            slots = _SSH_SLOTS[key] = asyncio.Semaphore(_SSH_CONCURRENCY)
        async with cancellation_slot(slots, cancel):
            return await self._run_remote_process(
                remote_cmd, timeout=timeout, cancel=cancel, stdin_data=stdin_data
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
        _glob_patterns(pattern)
        remote = self.resolve_remote_path(root, write=False)
        request = json.dumps((remote, self.workspace, self.allow_outside_read, pattern))
        res = await self._ssh_exec(shlex.join(["python3", "-I", "-c", _ssh_glob_script(), request]))
        if res.timed_out:
            raise TimeoutError(f"remote glob timed out ({remote})")
        if res.exit_code == 40:
            raise FileNotFoundError(remote)
        if res.exit_code == 41:
            raise SandboxViolationError(f"remote glob root escapes workspace: {root}")
        if res.exit_code == 42:
            raise NotADirectoryError(remote)
        if res.exit_code != 0:
            raise OSError(f"remote glob requires working python3 ({remote}): {res.stderr.strip()}")
        try:
            matches = json.loads(res.stdout)
        except ValueError as exc:
            raise OSError(f"invalid remote glob response ({remote})") from exc
        if not isinstance(matches, list) or not all(isinstance(match, str) for match in matches):
            raise OSError(f"invalid remote glob response ({remote})")
        return matches

    async def exec_command(
        self,
        command: str | Sequence[str],
        *,
        cwd: str = ".",
        timeout: float = 60.0,
        env: Mapping[str, str] | None = None,
        cancel: CancellationToken | None = None,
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
