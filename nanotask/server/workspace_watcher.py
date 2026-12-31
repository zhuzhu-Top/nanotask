"""Shared event-driven workspace watcher registry (native OS events locally, shared Git/SFTP remotely)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncssh
from watchfiles import awatch

from nanotask.core import ExecutionTarget
from nanotask.platform import LocalTarget, SSHTarget

_IGNORED_DIRS = frozenset({
    ".git",
    ".nanotask",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
})
_REMOTE_POLL_SECONDS = 3.5
_SFTP_WATCH_MAX_DEPTH = 2
_SFTP_WATCH_MAX_ENTRIES = 1500


def _make_watch_filter(root: Path) -> Callable[[Any, str], bool]:
    root_parts = root.resolve().parts
    root_len = len(root_parts)

    def _accept(_change: Any, path_str: str) -> bool:
        rel_parts = Path(path_str).parts[root_len:]
        for part in rel_parts:
            if part in _IGNORED_DIRS or part.startswith("."):
                return False
        return True

    return _accept


async def _remote_sftp_digest(target: SSHTarget) -> str:
    """Compute a lightweight bounded-depth SFTP mtime+size digest for non-Git remote workspaces."""
    sftp = await target.open_sftp()
    frontier: list[tuple[str, int]] = [(target.workspace.rstrip("/") or "/", 0)]
    h = hashlib.sha256()
    seen = 0
    while frontier and seen < _SFTP_WATCH_MAX_ENTRIES:
        directory, depth = frontier.pop(0)
        try:
            entries = await sftp.readdir(directory)
        except asyncssh.SFTPError:
            continue
        for entry in sorted(entries, key=lambda e: str(e.filename)):
            name = str(entry.filename)
            if name in {".", "..", ""} or name in _IGNORED_DIRS or name.startswith("."):
                continue
            attrs = entry.attrs
            mode = attrs.permissions or 0
            if stat.S_ISLNK(mode):
                continue
            full = f"{directory}/{name}" if directory != "/" else f"/{name}"
            h.update(f"{full}:{attrs.mtime}:{attrs.size}:{mode}\n".encode("utf-8", errors="ignore"))
            seen += 1
            if seen >= _SFTP_WATCH_MAX_ENTRIES:
                break
            if stat.S_ISDIR(mode) and depth + 1 < _SFTP_WATCH_MAX_DEPTH:
                frontier.append((full, depth + 1))
    return h.hexdigest()


@dataclass(slots=True)
class _SharedWatcher:
    key: tuple[str, str]
    host_id: str
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    subscribers: dict[int, asyncio.Queue[dict[str, Any]]] = field(default_factory=dict)
    task: asyncio.Task[None] | None = None

    def broadcast(self, event: dict[str, Any]) -> None:
        for queue in list(self.subscribers.values()):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)


class WorkspaceWatcherRegistry:
    """Deduplicates live workspace watchers per (host_id, workspace) across all WebSocket clients."""

    def __init__(self, target_factory: Callable[[str], ExecutionTarget]) -> None:
        self._target_factory = target_factory
        self._watchers: dict[tuple[str, str], _SharedWatcher] = {}
        self._next_sub_id = 1

    def subscribe(self, host_id: str) -> tuple[tuple[str, str], int, asyncio.Queue[dict[str, Any]]]:
        target = self._target_factory(host_id)
        key = (host_id, target.workspace)
        watcher = self._watchers.get(key)
        if watcher is None:
            watcher = _SharedWatcher(key=key, host_id=host_id)
            self._watchers[key] = watcher
            watcher.task = asyncio.create_task(self._run_watcher(watcher, target))
        sub_id = self._next_sub_id
        self._next_sub_id += 1
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=32)
        watcher.subscribers[sub_id] = queue
        return key, sub_id, queue

    async def unsubscribe(self, key: tuple[str, str], sub_id: int) -> None:
        watcher = self._watchers.get(key)
        if watcher is None:
            return
        watcher.subscribers.pop(sub_id, None)
        if not watcher.subscribers:
            self._watchers.pop(key, None)
            await self._stop_watcher(watcher)

    async def close(self) -> None:
        watchers = list(self._watchers.values())
        self._watchers.clear()
        await asyncio.gather(*(self._stop_watcher(w) for w in watchers), return_exceptions=True)

    @staticmethod
    async def _stop_watcher(watcher: _SharedWatcher) -> None:
        watcher.stop_event.set()
        if watcher.task is not None and not watcher.task.done():
            watcher.task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watcher.task

    async def _run_watcher(self, watcher: _SharedWatcher, target: ExecutionTarget) -> None:
        try:
            if isinstance(target, LocalTarget):
                await self._watch_local(watcher, Path(target.workspace))
            else:
                await self._watch_remote(watcher, target)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            watcher.broadcast({"type": "workspace.error", "host_id": watcher.host_id, "error": str(exc)})

    async def _watch_local(self, watcher: _SharedWatcher, root: Path) -> None:
        watch_filter = _make_watch_filter(root)
        async for changes in awatch(
            root,
            watch_filter=watch_filter,
            debounce=300,
            step=100,
            stop_event=watcher.stop_event,
        ):
            if changes:
                watcher.broadcast({"type": "workspace.changed", "host_id": watcher.host_id})

    async def _watch_remote(self, watcher: _SharedWatcher, target: ExecutionTarget) -> None:
        last_digest = ""
        is_git: bool | None = None
        while not watcher.stop_event.is_set():
            try:
                if is_git is None:
                    probe = await target.exec_command(["git", "rev-parse", "--is-inside-work-tree"], timeout=8.0)
                    is_git = probe.exit_code == 0 and probe.stdout.strip().lower() == "true"
                if is_git:
                    res = await target.exec_command(["git", "status", "--porcelain"], timeout=8.0)
                    digest = res.stdout if res.exit_code == 0 else ""
                elif isinstance(target, SSHTarget):
                    digest = await _remote_sftp_digest(target)
                else:
                    digest = ""
                if last_digest and digest != last_digest:
                    watcher.broadcast({"type": "workspace.changed", "host_id": watcher.host_id})
                last_digest = digest
            except asyncio.CancelledError:
                return
            except Exception as exc:
                watcher.broadcast({"type": "workspace.error", "host_id": watcher.host_id, "error": str(exc)})
            try:
                await asyncio.wait_for(watcher.stop_event.wait(), timeout=_REMOTE_POLL_SECONDS)
            except TimeoutError:
                continue
