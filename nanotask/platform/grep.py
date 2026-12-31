"""Workspace-scoped text search with an optional ripgrep fast path."""

from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import shlex
import stat
import time
from collections.abc import AsyncIterator
from itertools import pairwise
from pathlib import Path, PurePosixPath
from typing import Any

import asyncssh

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import ExecutionTarget
from nanotask.platform.sandbox import SandboxViolationError
from nanotask.platform.target import LocalTarget, SSHTarget

_MAX_FILE_BYTES = 2_000_000
_NOISE = (".venv", "venv", "node_modules", "__pycache__", ".mypy_cache",
          ".pytest_cache", ".ruff_cache", "ui_dist")
_SFTP_GREP_CONCURRENCY = 8
_SFTP_GREP_TIMEOUT_S = 25.0
_SFTP_GREP_MAX_DIRS = 1500


def _parse_rg_json_hits(stdout: str, *, prefix: str, cap: int) -> list[str]:
    hits: list[str] = []
    for raw_line in stdout.splitlines():
        if not raw_line:
            continue
        try:
            event = json.loads(raw_line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "match":
            continue
        data = event.get("data")
        if not isinstance(data, dict):
            continue
        path_obj = data.get("path")
        lines_obj = data.get("lines")
        line_number = data.get("line_number")
        if not isinstance(path_obj, dict) or not isinstance(lines_obj, dict) or not isinstance(line_number, int):
            continue
        rel_path = str(path_obj.get("text", "")).removeprefix("./")
        text = str(lines_obj.get("text", "")).removesuffix("\n").removesuffix("\r")
        hits.append(f"{prefix}{rel_path}:{line_number}:{text}")
        if len(hits) >= cap:
            break
    return hits


def _split_globs(glob_pattern: str) -> tuple[str, ...]:
    parts = tuple(p.strip() for p in glob_pattern.split(",") if p.strip())
    return parts or ("*",)


def _rg_glob_args(glob_pattern: str) -> list[str] | None:
    parts = _split_globs(glob_pattern)
    if any(p.startswith("!") for p in parts):
        return None
    return [f"--glob={p}" for p in parts]


async def _remote_ripgrep(
    target: SSHTarget,
    pattern: str,
    glob_pattern: str,
    cap: int,
    rel_root: str,
    cancel: CancellationToken | None,
    *,
    case_sensitive: bool = True,
) -> list[str] | None:
    glob_args = _rg_glob_args(glob_pattern)
    if glob_args is None:
        return None
    argv = [
        "rg", "--json", "--no-config", "--no-follow", "--no-ignore", "--hidden",
        "--sort=path", "--path-separator=/",
        "--max-filesize", str(_MAX_FILE_BYTES), "--max-count", str(cap),
        *([] if case_sensitive else ["--ignore-case"]),
        *glob_args,
        *(f"--iglob=!{name}" if "/" not in name else f"--iglob=!**/{name}" for name in _exclusions(rel_root)),
        "-e", pattern, "--", ".",
    ]
    result = await target.exec_command(argv, cwd=rel_root, timeout=15.0, cancel=cancel)
    if result.timed_out:
        raise TimeoutError("remote grep search timed out")
    if result.exit_code not in (0, 1):
        return None
    prefix = "" if rel_root == "." else rel_root + "/"
    return _parse_rg_json_hits(result.stdout, prefix=prefix, cap=cap)


async def _remote_posix_grep(
    target: SSHTarget,
    pattern: str,
    glob_pattern: str,
    cap: int,
    rel_root: str,
    cancel: CancellationToken | None,
    *,
    case_sensitive: bool = True,
) -> list[str] | None:
    globs = _split_globs(glob_pattern)
    if any(p.startswith("!") for p in globs):
        return None
    excl_dirs = [f"--exclude-dir={PurePosixPath(name).name}" for name in _exclusions(rel_root)]
    includes = [] if globs == ("*",) else [f"--include={p}" for p in globs]
    # Run standard POSIX/BSD/GNU grep (binary-skip -I, ERE -E, line numbers -n, max -m cap).
    flags = "-rnEI" if case_sensitive else "-rnEIi"
    parts = ["grep", flags, "-m", str(cap), *excl_dirs, *includes, "-e", pattern, "--", "."]
    cmd = f"{shlex.join(parts)} | head -n {int(cap)}"
    result = await target.exec_command(cmd, cwd=rel_root, timeout=15.0, cancel=cancel)
    if result.timed_out:
        raise TimeoutError(f"remote grep timed out searching {rel_root!r}; narrow 'path' or 'glob_pattern'")
    if result.exit_code not in (0, 1):
        return None
    prefix = "" if rel_root == "." else rel_root + "/"
    hits: list[str] = []
    for raw_line in result.stdout.splitlines():
        if not raw_line:
            continue
        cleaned = prefix + raw_line.removeprefix("./").removesuffix("\r")
        hits.append(cleaned)
        if len(hits) >= cap:
            break
    return hits


def _match_bytes(display_path: str, raw: bytes, regex: re.Pattern[str], remaining: int) -> list[str]:
    if not raw or len(raw) > _MAX_FILE_BYTES or b"\x00" in raw:
        return []
    hits: list[str] = []
    for number, line in enumerate(raw.decode("utf-8", errors="replace").removesuffix("\n").split("\n"), 1):
        line = line.removesuffix("\r")
        if regex.search(line):
            hits.append(f"{display_path}:{number}:{line}")
            if len(hits) >= remaining:
                break
    return hits


async def _sftp_read_one(
    sftp: asyncssh.SFTPClient,
    sem: asyncio.Semaphore,
    remote_path: str,
    cancel: CancellationToken | None,
) -> bytes | None:
    if cancel is not None:
        cancel.raise_if_cancelled()
    async with sem:
        try:
            async with sftp.open(remote_path, "rb", encoding=None) as handle:
                data: bytes | str = await handle.read(_MAX_FILE_BYTES + 1)
                return data if isinstance(data, bytes) else data.encode("utf-8")
        except (OSError, asyncssh.SFTPError):
            return None


async def _sftp_scan_dir(
    sftp: asyncssh.SFTPClient,
    sem: asyncio.Semaphore,
    directory: str,
    rel_sub: str,
    prefix: str,
    glob_pattern: str,
    exclusions: tuple[str, ...],
    cancel: CancellationToken | None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    if cancel is not None:
        cancel.raise_if_cancelled()
    async with sem:
        try:
            entries = await sftp.readdir(directory)
        except asyncssh.SFTPError:
            return [], []
    sub_dirs: list[tuple[str, str]] = []
    sub_files: list[tuple[str, str]] = []
    dir_base = directory.rstrip("/")
    for entry in sorted(entries, key=lambda e: str(e.filename)):
        name = str(entry.filename)
        if name in {".", "..", ""}:
            continue
        mode = entry.attrs.permissions or 0
        if stat.S_ISLNK(mode):
            continue
        rel_from_base = f"{rel_sub}/{name}" if rel_sub else name
        if _excluded(rel_from_base, exclusions):
            continue
        full_remote = f"{dir_base}/{name}"
        if stat.S_ISDIR(mode):
            sub_dirs.append((full_remote, rel_from_base))
        elif stat.S_ISREG(mode) and int(entry.attrs.size or 0) <= _MAX_FILE_BYTES and _matches_glob(rel_from_base, glob_pattern):
            sub_files.append((f"{prefix}/{rel_from_base}" if prefix else rel_from_base, full_remote))
    return sub_dirs, sub_files


async def _sftp_grep(
    sftp: asyncssh.SFTPClient,
    base_remote: str,
    rel_root: str,
    regex: re.Pattern[str],
    glob_pattern: str,
    cap: int,
    cancel: CancellationToken | None,
    *,
    single_file: bool,
    timeout: float = _SFTP_GREP_TIMEOUT_S,
    max_dirs: int = _SFTP_GREP_MAX_DIRS,
) -> list[str]:
    sem = asyncio.Semaphore(_SFTP_GREP_CONCURRENCY)
    if single_file:
        if not _matches_glob(PurePosixPath(rel_root).name, glob_pattern):
            return []
        raw = await _sftp_read_one(sftp, sem, base_remote, cancel)
        return _match_bytes(rel_root, raw, regex, cap) if raw is not None else []

    deadline = time.monotonic() + timeout
    prefix = "" if rel_root == "." else rel_root
    exclusions = _exclusions(rel_root)
    frontier: list[tuple[str, str]] = [(base_remote, "")]
    hits: list[str] = []
    dirs_visited = 0

    while frontier:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if time.monotonic() >= deadline or dirs_visited >= max_dirs:
            if hits:
                return hits[:cap]
            raise TimeoutError(
                f"remote SFTP grep exceeded search budget ({rel_root}); narrow 'path' or 'glob_pattern'"
            )
        dirs_visited += len(frontier)
        results = await asyncio.gather(
            *(_sftp_scan_dir(sftp, sem, d, r, prefix, glob_pattern, exclusions, cancel) for d, r in frontier)
        )
        frontier = [sd for sub_dirs, _ in results for sd in sub_dirs]
        batch_files = sorted(sf for _, sub_files in results for sf in sub_files)
        for start in range(0, len(batch_files), _SFTP_GREP_CONCURRENCY):
            if time.monotonic() >= deadline:
                return hits[:cap] if hits else _raise_sftp_timeout(rel_root)
            chunk = batch_files[start : start + _SFTP_GREP_CONCURRENCY]
            payloads = await asyncio.gather(*(_sftp_read_one(sftp, sem, rp, cancel) for _, rp in chunk))
            for (display, _), raw in zip(chunk, payloads, strict=True):
                if raw is not None:
                    hits.extend(_match_bytes(display, raw, regex, cap - len(hits)))
                    if len(hits) >= cap:
                        return hits[:cap]
    return hits


def _raise_sftp_timeout(rel_root: str) -> list[str]:
    raise TimeoutError(f"remote SFTP grep timed out ({rel_root}); narrow 'path' or 'glob_pattern'")


async def _remote_grep(
    target: SSHTarget,
    pattern: str,
    regex: re.Pattern[str],
    glob_pattern: str,
    cap: int,
    root: str,
    cancel: CancellationToken | None,
    *,
    case_sensitive: bool = True,
) -> list[str]:
    workspace = PurePosixPath(target.workspace)
    requested = PurePosixPath(target.resolve_remote_path(root))
    if not requested.is_relative_to(workspace):
        raise SandboxViolationError(f"grep root escapes workspace: {root}")
    rel_root = requested.relative_to(workspace).as_posix()
    if _excluded(rel_root, (".git",)):
        raise SandboxViolationError("grep inside .git is forbidden")
    sftp = await target.open_sftp()
    rel_parts = requested.relative_to(workspace).parts
    current = workspace
    for part in rel_parts:
        current = current / part
        try:
            attrs = await sftp.lstat(current.as_posix())
        except asyncssh.SFTPNoSuchFile as exc:
            raise FileNotFoundError(requested.as_posix()) from exc
        except asyncssh.SFTPError as exc:
            raise OSError(f"remote grep lstat failed ({current.as_posix()}): {exc}") from exc
        if stat.S_ISLNK(attrs.permissions or 0):
            raise SandboxViolationError(f"grep root traverses a symlink: {current.as_posix()}")
    try:
        root_attrs = await sftp.lstat(requested.as_posix())
    except asyncssh.SFTPNoSuchFile as exc:
        raise FileNotFoundError(requested.as_posix()) from exc
    except asyncssh.SFTPError as exc:
        raise OSError(f"remote grep lstat failed ({requested.as_posix()}): {exc}") from exc
    mode = root_attrs.permissions or 0
    if stat.S_ISLNK(mode):
        raise SandboxViolationError(f"grep root traverses a symlink: {requested.as_posix()}")
    is_file = stat.S_ISREG(mode)
    is_dir = stat.S_ISDIR(mode)
    if not (is_file or is_dir):
        raise ValueError(f"grep target is not a regular file or directory: {root}")
    if is_dir:
        rg_hits = await _remote_ripgrep(
            target, pattern, glob_pattern, cap, rel_root, cancel, case_sensitive=case_sensitive,
        )
        if rg_hits is not None:
            return rg_hits
        posix_hits = await _remote_posix_grep(
            target, pattern, glob_pattern, cap, rel_root, cancel, case_sensitive=case_sensitive,
        )
        if posix_hits is not None:
            return posix_hits
    return await _sftp_grep(
        sftp, requested.as_posix(), rel_root, regex, glob_pattern, cap, cancel, single_file=is_file,
    )


def _exclusions(root: str) -> tuple[str, ...]:
    noise = (*_NOISE, ".nanotask/worktrees")
    return (".git",) if _excluded(root, noise) else (".git", *noise)


def _excluded(path: str, exclusions: tuple[str, ...]) -> bool:
    parts = PurePosixPath(path.casefold()).parts
    return any(p in exclusions for p in parts) or (
        ".nanotask/worktrees" in exclusions and ".nanotask/worktrees" in
        (f"{a}/{b}" for a, b in pairwise(parts))
    )


def _render(hits: list[str], cap: int) -> str:
    if len(hits) >= cap:
        return "\n".join(hits[:cap]) + f"\n... (capped at {cap} matches)"
    return "\n".join(hits) or "(no matches)"


async def _grep_root(target: ExecutionTarget, root: str) -> tuple[str, bool]:
    if isinstance(target, LocalTarget):
        if _excluded(target.sandbox.normalize_path(root).as_posix(), (".git",)):
            raise SandboxViolationError("grep inside .git is forbidden")
        resolved = target.sandbox.resolve(root, must_exist=True)
        if not resolved.is_relative_to(target.sandbox.root):
            raise SandboxViolationError(f"grep root escapes workspace: {root}")
        root = resolved.relative_to(target.sandbox.root).as_posix()
        is_file, is_dir = resolved.is_file(), resolved.is_dir()
    else:
        st = await target.stat(root)
        is_file, is_dir = st.is_file, st.is_dir
    if _excluded(root, (".git",)):
        raise SandboxViolationError("grep inside .git is forbidden")
    if not (is_file or is_dir):
        raise ValueError(f"grep target is not a regular file or directory: {root}")
    return root, is_file


async def _ripgrep(
    target: ExecutionTarget, pattern: str, glob_pattern: str, cap: int, root: str,
    cancel: CancellationToken | None,
    *,
    case_sensitive: bool = True,
) -> list[str] | None:
    # Custom targets do not necessarily enforce the same sandbox/cwd semantics.
    if not isinstance(target, LocalTarget):
        return None
    glob_args = _rg_glob_args(glob_pattern)
    if glob_args is None:
        return None
    argv = [
        "rg", "--no-config", "--no-follow", "--no-ignore", "--hidden", "--color=never",
        "--no-heading", "--with-filename", "--line-number", "--sort=path", "--path-separator=/",
        "--max-filesize", str(_MAX_FILE_BYTES), "--max-count", str(cap),
        *([] if case_sensitive else ["--ignore-case"]),
        *glob_args,
        *(f"--iglob=!{name}" if "/" not in name else f"--iglob=!**/{name}" for name in _exclusions(root)),
        "-e", pattern, "--", ".",
    ]
    try:
        result = await target.exec_command(argv, cwd=root, timeout=15.0, cancel=cancel)
    except FileNotFoundError:
        return None
    if result.timed_out:
        raise TimeoutError("ripgrep search timed out")
    if result.exit_code not in (0, 1):
        return None
    prefix = "" if root == "." else root + "/"
    lines = result.stdout.split("\n", maxsplit=cap)[:cap]
    return [prefix + line.removeprefix("./").removesuffix("\r") for line in lines if line]


def _local_paths(base: Path, glob_pattern: str, exclusions: tuple[str, ...]) -> list[str]:
    paths = []
    for current, dirs, files in os.walk(base, followlinks=False):
        directory = Path(current)
        dirs[:] = [name for name in dirs if not (directory / name).is_symlink()
                   and not _excluded((directory / name).relative_to(base).as_posix(), exclusions)]
        for name in files:
            candidate = directory / name
            rel = candidate.relative_to(base).as_posix()
            if _excluded(rel, exclusions) or candidate.is_symlink():
                continue
            if _matches_glob(rel, glob_pattern):
                paths.append(rel)
    return sorted(paths)


async def _fallback_paths(
    target: ExecutionTarget, glob_pattern: str, root: str, cancel: CancellationToken | None, *, single_file: bool,
) -> AsyncIterator[str]:
    if single_file:
        if _matches_glob(PurePosixPath(root).name, glob_pattern):
            yield root
        return
    exclusions = _exclusions(root)
    if isinstance(target, LocalTarget):
        for rel in await asyncio.to_thread(_local_paths, target.sandbox.root / root, glob_pattern, exclusions):
            path = (PurePosixPath(root) / rel).as_posix()
            resolved = target.sandbox.resolve(path)
            if resolved == target.sandbox.root / path:
                yield path
        return
    for path in await target.glob(glob_pattern, root=root):
        candidate = PurePosixPath(path)
        if _excluded(candidate.relative_to(root).as_posix() if candidate.is_relative_to(root) else path, exclusions):
            continue
        yield path


def _matches_glob(path: str, pattern: str) -> bool:
    name = PurePosixPath(path).name
    return any(
        fnmatch.fnmatchcase(path, part) or fnmatch.fnmatchcase(name, part)
        for part in _split_globs(pattern)
    )


async def _python_grep(
    target: ExecutionTarget, regex: re.Pattern[str], glob_pattern: str, cap: int, root: str,
    cancel: CancellationToken | None, *, single_file: bool,
) -> list[str]:
    hits: list[str] = []
    async for path in _fallback_paths(target, glob_pattern, root, cancel, single_file=single_file):
        if cancel is not None:
            cancel.raise_if_cancelled()
        try:
            st = await target.stat(path)
            if not st.is_file or st.size > _MAX_FILE_BYTES:
                continue
            raw = await target.read_bytes(path, max_bytes=_MAX_FILE_BYTES + 1)
        except OSError:
            continue
        if len(raw) > _MAX_FILE_BYTES or b"\x00" in raw:
            continue
        if not raw:
            continue
        for number, line in enumerate(raw.decode("utf-8", errors="replace").removesuffix("\n").split("\n"), 1):
            line = line.removesuffix("\r")
            if regex.search(line):
                hits.append(f"{path}:{number}:{line}")
                if len(hits) >= cap:
                    return hits
    return hits


async def grep_target(
    target: ExecutionTarget, pattern: str, glob_pattern: str = "*", max_matches: int = 100,
    *, root: str = ".", cancel: CancellationToken | None = None,
) -> str:
    if max_matches < 1:
        raise ValueError("max_matches must be positive")
    if "\0" in pattern or "\0" in glob_pattern:
        raise ValueError("grep arguments must not contain NUL")
    if cancel is not None:
        cancel.raise_if_cancelled()
    regex = re.compile(pattern)
    if isinstance(target, SSHTarget):
        return _render(
            await _remote_grep(target, pattern, regex, glob_pattern, max_matches, root, cancel),
            max_matches,
        )
    root, single_file = await _grep_root(target, root)
    hits = None if single_file else await _ripgrep(target, pattern, glob_pattern, max_matches, root, cancel)
    if hits is None:
        hits = await _python_grep(
            target, regex, glob_pattern, max_matches, root, cancel, single_file=single_file,
        )
    return _render(hits, max_matches)


async def grep_target_matches(
    target: ExecutionTarget,
    query: str,
    *,
    is_regex: bool = False,
    case_sensitive: bool = False,
    include_glob: str = "*",
    max_matches: int = 200,
    root: str = ".",
    cancel: CancellationToken | None = None,
) -> list[dict[str, Any]]:
    """Structured workspace search reusing ripgrep / native SFTP fast paths."""
    if max_matches < 1:
        raise ValueError("max_matches must be positive")
    if "\0" in query or "\0" in include_glob:
        raise ValueError("grep arguments must not contain NUL")
    if cancel is not None:
        cancel.raise_if_cancelled()
    pattern = query if is_regex else re.escape(query)
    flags = 0 if case_sensitive else re.IGNORECASE
    regex = re.compile(pattern, flags)
    glob_pat = include_glob.strip() or "*"

    if isinstance(target, SSHTarget):
        raw_hits = await _remote_grep(
            target, pattern, regex, glob_pat, max_matches, root, cancel, case_sensitive=case_sensitive,
        )
    else:
        resolved_root, single_file = await _grep_root(target, root)
        rg_hits = (
            None
            if single_file
            else await _ripgrep(
                target, pattern, glob_pat, max_matches, resolved_root, cancel, case_sensitive=case_sensitive,
            )
        )
        if rg_hits is None:
            raw_hits = await _python_grep(
                target, regex, glob_pat, max_matches, resolved_root, cancel, single_file=single_file,
            )
        else:
            raw_hits = rg_hits

    matches: list[dict[str, Any]] = []
    for item in raw_hits[:max_matches]:
        parts = item.split(":", 2)
        if len(parts) < 3:
            continue
        rel_path, line_str, text = parts
        if not line_str.isdigit():
            continue
        m = regex.search(text)
        col = (m.start() + 1) if m is not None else 1
        matches.append({"path": rel_path, "line": int(line_str), "column": col, "text": text[:400]})
    return matches
