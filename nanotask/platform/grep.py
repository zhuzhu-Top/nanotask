"""IDE workspace search (`grep_target_matches`) backed by ripgrep (fail-fast on remote SSH)."""

from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
import stat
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


def _rg_glob_args(glob_pattern: str) -> list[str]:
    return [f"--glob={p}" for p in _split_globs(glob_pattern)]


async def _remote_ripgrep(
    target: SSHTarget,
    pattern: str,
    glob_pattern: str,
    cap: int,
    rel_root: str,
    cancel: CancellationToken | None,
    *,
    single_file: bool,
    case_sensitive: bool = True,
) -> list[str]:
    if single_file:
        if not _matches_glob(PurePosixPath(rel_root).name, glob_pattern):
            return []
        rg_cwd = PurePosixPath(rel_root).parent.as_posix() or "."
        rg_target = PurePosixPath(rel_root).name
        glob_args: list[str] = []
    else:
        rg_cwd = rel_root
        rg_target = "."
        glob_args = _rg_glob_args(glob_pattern)

    argv = [
        "rg", "--json", "--no-config", "--no-follow", "--hidden",
        "--sort=path", "--path-separator=/",
        "--max-filesize", str(_MAX_FILE_BYTES), "--max-count", str(cap),
        *([] if case_sensitive else ["--ignore-case"]),
        *glob_args,
        *(f"--iglob=!{name}" if "/" not in name else f"--iglob=!**/{name}" for name in _exclusions(rg_cwd)),
        "-e", pattern, "--", rg_target,
    ]
    result = await target.exec_command(argv, cwd=rg_cwd, timeout=15.0, cancel=cancel)
    if result.timed_out:
        raise TimeoutError(f"remote rg timed out searching {rel_root!r}; narrow directory or glob")
    if result.exit_code == 127:
        raise RuntimeError(
            f"ripgrep ('rg') is not installed on remote host '{target.name}'; install rg to use remote IDE search"
        )
    if result.exit_code not in (0, 1):
        raise RuntimeError(f"remote rg failed (exit={result.exit_code}): {result.stderr.strip() or 'unknown error'}")
    prefix = "" if rg_cwd == "." else rg_cwd + "/"
    return _parse_rg_json_hits(result.stdout, prefix=prefix, cap=cap)


async def _remote_grep(
    target: SSHTarget,
    pattern: str,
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
    return await _remote_ripgrep(
        target, pattern, glob_pattern, cap, rel_root, cancel,
        single_file=is_file, case_sensitive=case_sensitive,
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


async def _grep_root(target: LocalTarget, root: str) -> tuple[str, bool]:
    if _excluded(target.sandbox.normalize_path(root).as_posix(), (".git",)):
        raise SandboxViolationError("grep inside .git is forbidden")
    resolved = target.sandbox.resolve(root, must_exist=True)
    if not resolved.is_relative_to(target.sandbox.root):
        raise SandboxViolationError(f"grep root escapes workspace: {root}")
    rel = resolved.relative_to(target.sandbox.root).as_posix()
    if _excluded(rel, (".git",)):
        raise SandboxViolationError("grep inside .git is forbidden")
    is_file, is_dir = resolved.is_file(), resolved.is_dir()
    if not (is_file or is_dir):
        raise ValueError(f"grep target is not a regular file or directory: {root}")
    return rel, is_file


async def _ripgrep(
    target: LocalTarget, pattern: str, glob_pattern: str, cap: int, root: str,
    cancel: CancellationToken | None,
    *,
    case_sensitive: bool = True,
) -> list[str] | None:
    glob_args = _rg_glob_args(glob_pattern)
    argv = [
        "rg", "--no-config", "--no-follow", "--hidden", "--color=never",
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


def _matches_glob(path: str, pattern: str) -> bool:
    name = PurePosixPath(path).name
    return any(
        fnmatch.fnmatchcase(path, part) or fnmatch.fnmatchcase(name, part)
        for part in _split_globs(pattern)
    )


async def _python_grep(
    target: LocalTarget, regex: re.Pattern[str], glob_pattern: str, cap: int, root: str,
    cancel: CancellationToken | None, *, single_file: bool,
) -> list[str]:
    hits: list[str] = []
    if single_file:
        candidates = [root] if _matches_glob(PurePosixPath(root).name, glob_pattern) else []
    else:
        exclusions = _exclusions(root)
        candidates = [
            (PurePosixPath(root) / rel).as_posix()
            for rel in await asyncio.to_thread(_local_paths, target.sandbox.root / root, glob_pattern, exclusions)
            if target.sandbox.resolve((PurePosixPath(root) / rel).as_posix()) == target.sandbox.root / (PurePosixPath(root) / rel).as_posix()
        ]
    for path in candidates:
        if cancel is not None:
            cancel.raise_if_cancelled()
        try:
            st = await target.stat(path)
            if not st.is_file or st.size > _MAX_FILE_BYTES:
                continue
            raw = await target.read_bytes(path, max_bytes=_MAX_FILE_BYTES + 1)
        except OSError:
            continue
        if len(raw) > _MAX_FILE_BYTES or b"\x00" in raw or not raw:
            continue
        for number, line in enumerate(raw.decode("utf-8", errors="replace").removesuffix("\n").split("\n"), 1):
            line = line.removesuffix("\r")
            if regex.search(line):
                hits.append(f"{path}:{number}:{line}")
                if len(hits) >= cap:
                    return hits
    return hits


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
    """Structured workspace search for the IDE Global Search panel (strict fail-fast ripgrep on SSH)."""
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
            target, pattern, glob_pat, max_matches, root, cancel, case_sensitive=case_sensitive,
        )
    elif isinstance(target, LocalTarget):
        resolved_root, single_file = await _grep_root(target, root)
        rg_hits = (
            None
            if single_file
            else await _ripgrep(
                target, pattern, glob_pat, max_matches, resolved_root, cancel, case_sensitive=case_sensitive,
            )
        )
        raw_hits = (
            await _python_grep(target, regex, glob_pat, max_matches, resolved_root, cancel, single_file=single_file)
            if rg_hits is None
            else rg_hits
        )
    else:
        raise TypeError(f"unsupported ExecutionTarget for grep_target_matches: {type(target).__name__}")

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
