"""Workspace-scoped text search with an optional ripgrep fast path."""

from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import re
from collections.abc import AsyncIterator
from itertools import pairwise
from pathlib import Path, PurePosixPath

from nanotask.core.cancellation import CancellationToken
from nanotask.core.protocols import ExecutionTarget
from nanotask.platform.sandbox import SandboxViolationError
from nanotask.platform.target import LocalTarget, SSHTarget

_MAX_FILE_BYTES = 2_000_000
_NOISE = (".venv", "venv", "node_modules", "__pycache__", ".mypy_cache",
          ".pytest_cache", ".ruff_cache", "ui_dist")

# The worker has no NanoTask dependency. JSON keeps paths and matched text intact over SSH.
_REMOTE_SEARCH = r"""
import fnmatch, json, os, re, stat, sys
from pathlib import Path

root, pattern, glob, exclusions, cap, limit = json.loads(sys.argv[1])
regex = re.compile(pattern)
base = Path(root)
for candidate in reversed((base, *base.parents)):
    if candidate != Path('.') and candidate.is_symlink():
        print('grep root traverses a symlink: ' + str(candidate), file=sys.stderr)
        sys.exit(3)

def excluded(path):
    parts = path.as_posix().casefold().split('/')
    return any(p in exclusions for p in parts) or any(
        a + '/' + b in exclusions for a, b in zip(parts, parts[1:])
    )

def fail(error):
    raise error

mode = base.stat().st_mode
if stat.S_ISREG(mode):
    paths = [base]
elif stat.S_ISDIR(mode):
    paths = []
    for current, dirs, files in os.walk(base, onerror=fail):
        directory = Path(current)
        dirs[:] = [d for d in dirs if not excluded((directory / d).relative_to(base))]
        paths.extend(directory / f for f in files if not excluded((directory / f).relative_to(base)))
else:
    raise ValueError('grep root is not a regular file or directory: ' + root)

hits = []
for path in sorted(paths, key=lambda p: p.as_posix()):
    name = path.relative_to(base).as_posix() if path != base else path.name
    if not (fnmatch.fnmatchcase(name, glob) or fnmatch.fnmatchcase(path.name, glob)):
        continue
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        continue
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            continue
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit or b'\0' in raw:
        continue
    text = raw.decode('utf-8', 'replace')
    if text.endswith('\n'):
        text = text[:-1]
    for number, line in enumerate(text.split('\n'), 1):
        if line.endswith('\r'):
            line = line[:-1]
        if regex.search(line):
            hits.append(f'{path.as_posix()}:{number}:{line}')
            if len(hits) >= cap:
                break
    if len(hits) >= cap:
        break
print(json.dumps(hits))
"""


async def _remote_grep(
    target: SSHTarget, pattern: str, glob_pattern: str, cap: int, root: str, cancel: CancellationToken | None,
) -> list[str]:
    workspace = PurePosixPath(target.workspace)
    requested = PurePosixPath(target.resolve_remote_path(root))
    if not requested.is_relative_to(workspace):
        raise SandboxViolationError(f"grep root escapes workspace: {root}")
    root = requested.relative_to(workspace).as_posix()
    if _excluded(root, (".git",)):
        raise SandboxViolationError("grep inside .git is forbidden")
    arguments = json.dumps([root, pattern, glob_pattern, _exclusions(root), cap, _MAX_FILE_BYTES])
    result = await target.exec_command(["python3", "-c", _REMOTE_SEARCH, arguments], timeout=15.0, cancel=cancel)
    if result.timed_out:
        raise TimeoutError("remote grep search timed out")
    if result.exit_code == 3:
        raise SandboxViolationError(result.stderr.strip())
    if result.exit_code == 127:
        raise FileNotFoundError("remote grep requires python3 on the SSH command PATH")
    if result.exit_code != 0:
        raise OSError(result.stderr.strip() or f"remote grep failed (exit {result.exit_code})")
    hits: list[str] = json.loads(result.stdout)
    return hits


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
) -> list[str] | None:
    # Custom targets do not necessarily enforce the same sandbox/cwd semantics.
    if not isinstance(target, LocalTarget):
        return None
    if glob_pattern.startswith("!"):
        # In the tool this is a filename pattern, not an rg override/exclusion.
        return None
    argv = [
        "rg", "--no-config", "--no-follow", "--no-ignore", "--hidden", "--color=never",
        "--no-heading", "--with-filename", "--line-number", "--sort=path", "--path-separator=/",
        "--max-filesize", str(_MAX_FILE_BYTES), "--max-count", str(cap),
        "--glob=" + glob_pattern,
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
    return fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(PurePosixPath(path).name, pattern)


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
        return _render(await _remote_grep(target, pattern, glob_pattern, max_matches, root, cancel), max_matches)
    root, single_file = await _grep_root(target, root)
    hits = None if single_file else await _ripgrep(target, pattern, glob_pattern, max_matches, root, cancel)
    if hits is None:
        hits = await _python_grep(
            target, regex, glob_pattern, max_matches, root, cancel, single_file=single_file,
        )
    return _render(hits, max_matches)
