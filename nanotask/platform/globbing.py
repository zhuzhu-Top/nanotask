"""Workspace-scoped glob expansion and traversal (local scandir + native SFTP)."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import re
import stat
import sys
from pathlib import Path

import asyncssh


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


def glob_patterns(pattern: str) -> set[tuple[str, ...]]:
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
                for a, b in zip(cuts, cuts[1:], strict=False)
            )
            continue
        if branch.startswith(("/", "\\")) or re.match(r"^[a-zA-Z]:", branch) or ".." in branch.split("/"):
            raise ValueError("glob pattern must be relative to its root and cannot contain '..' components")
        parts = tuple(part for part in branch.split("/") if part not in {"", "."})
        if parts:
            paths.add(parts if "/" in branch else ("**", *parts))
    return paths


def glob_step(states: set[tuple[str, ...]], name: str) -> set[tuple[str, ...]]:
    next_states = set()
    for state in states:
        while state and state[0] == "**":
            next_states.add(state)  # Consume one component and keep recursing.
            state = state[1:]  # Or consume zero components.
        if state and fnmatch.fnmatchcase(name, state[0]):
            next_states.add(state[1:])
    return next_states


def glob_walk(base: Path, workspace: Path, patterns: set[tuple[str, ...]]) -> list[str]:
    """Walk a canonical local root without following or returning symlinks or junctions."""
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
                next_states = glob_step(states, entry.name)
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


async def sftp_glob_walk(
    sftp: asyncssh.SFTPClient,
    base_remote: str,
    prefix: str,
    patterns: set[tuple[str, ...]],
    *,
    concurrency: int = 8,
) -> list[str]:
    """Walk a canonical remote directory over native SFTP without following symlinks."""
    sem = asyncio.Semaphore(concurrency)
    matches: set[str] = set()
    frontier: list[tuple[str, str, set[tuple[str, ...]]]] = [(base_remote, prefix, patterns)]

    async def _scan_dir(
        directory: str, rel: str, states: set[tuple[str, ...]],
    ) -> list[tuple[str, str, set[tuple[str, ...]]]]:
        async with sem:
            try:
                entries = await sftp.readdir(directory)
            except asyncssh.SFTPNoSuchFile:
                return []
            except asyncssh.SFTPPermissionDenied as exc:
                raise PermissionError(f"remote glob permission denied ({directory}): {exc}") from exc
            except asyncssh.SFTPError as exc:
                raise OSError(f"remote glob failed ({directory}): {exc}") from exc
        next_dirs: list[tuple[str, str, set[tuple[str, ...]]]] = []
        dir_base = directory.rstrip("/")
        for entry in entries:
            name = str(entry.filename)
            if name in {".", "..", ""}:
                continue
            next_states = glob_step(states, name)
            if not next_states:
                continue
            mode = entry.attrs.permissions or 0
            if stat.S_ISLNK(mode):
                continue
            rel_path = f"{rel}/{name}" if rel else name
            if any(all(part == "**" for part in tail) for tail in next_states):
                matches.add(rel_path)
            if stat.S_ISDIR(mode) and any(next_states):
                next_dirs.append((f"{dir_base}/{name}", rel_path, next_states))
        return next_dirs

    while frontier:
        batches = await asyncio.gather(*(_scan_dir(d, r, s) for d, r, s in frontier))
        frontier = [item for batch in batches for item in batch]
    return sorted(matches)


async def sftp_rmtree(sftp: asyncssh.SFTPClient, remote: str) -> None:
    """Recursively delete a remote file, symlink, or directory via native SFTP without following symlinks."""
    attrs = await sftp.lstat(remote)
    mode = attrs.permissions or 0
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        await sftp.remove(remote)
        return
    stack: list[tuple[str, bool]] = [(remote.rstrip("/") or "/", False)]
    while stack:
        current, visited = stack.pop()
        if visited:
            await sftp.rmdir(current)
            continue
        stack.append((current, True))
        for entry in await sftp.readdir(current):
            name = str(entry.filename)
            if name in {".", "..", ""}:
                continue
            child = f"{current}/{name}" if current != "/" else f"/{name}"
            child_mode = entry.attrs.permissions or 0
            if stat.S_ISDIR(child_mode) and not stat.S_ISLNK(child_mode):
                stack.append((child, False))
            else:
                await sftp.remove(child)
