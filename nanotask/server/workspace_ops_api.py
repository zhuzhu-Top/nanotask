"""Workspace CRUD, multi-file grep/replace, and live workspace watcher WebSocket."""

from __future__ import annotations

import asyncio
import fnmatch
import os
import re
import shutil
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

from nanotask.core import ExecutionTarget
from nanotask.platform import LocalTarget, SandboxViolationError, SSHTarget
from nanotask.server.hub import ControlPlaneHub

_IGNORED_DIRS = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
})
_MAX_GREP_FILE_BYTES = 512_000


def register_workspace_ops_routes(app: web.Application, hub: ControlPlaneHub) -> None:
    app.add_routes([
        web.post("/api/workspace/mkdir", _make_mkdir_handler(hub)),
        web.post("/api/workspace/rename", _make_rename_handler(hub)),
        web.post("/api/workspace/delete", _make_delete_handler(hub)),
        web.post("/api/workspace/grep", _make_grep_handler(hub)),
        web.post("/api/workspace/replace", _make_replace_handler(hub)),
        web.get("/ws/workspace-watch", _make_watch_ws_handler(hub)),
    ])


def _get_target(hub: ControlPlaneHub, host_id: str) -> ExecutionTarget:
    return hub.hosts.create_execution_target(host_id or "local")


def _compile_search_regex(
    query: str, *, is_regex: bool, case_sensitive: bool
) -> re.Pattern[str]:
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = query if is_regex else re.escape(query)
    return re.compile(pattern, flags)


def _match_include_glob(rel_path: str, include_glob: str) -> bool:
    if not include_glob.strip():
        return True
    norm = rel_path.replace("\\", "/")
    patterns = [p.strip() for p in include_glob.split(",") if p.strip()]
    if not patterns:
        return True
    name = norm.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(norm, p) or fnmatch.fnmatch(name, p) for p in patterns)


def _grep_local(
    root: Path,
    rx: re.Pattern[str],
    include_glob: str,
    max_matches: int,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith(".")
        )
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            full = Path(dirpath) / fname
            rel = full.relative_to(root).as_posix()
            if not _match_include_glob(rel, include_glob):
                continue
            try:
                if full.stat().st_size > _MAX_GREP_FILE_BYTES:
                    continue
                raw = full.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:4096]:
                continue
            text = raw.decode("utf-8", errors="replace")
            for idx, line in enumerate(text.splitlines(), start=1):
                m = rx.search(line)
                if m is None:
                    continue
                matches.append({
                    "path": rel,
                    "line": idx,
                    "column": m.start() + 1,
                    "text": line[:400],
                })
                if len(matches) >= max_matches:
                    return matches
    return matches


async def _grep_remote(
    target: ExecutionTarget,
    rx: re.Pattern[str],
    include_glob: str,
    max_matches: int,
) -> list[dict[str, Any]]:
    raw_paths = await target.glob("*")
    matches: list[dict[str, Any]] = []
    for raw_p in raw_paths:
        rel = raw_p.replace("\\", "/").lstrip("./")
        parts = rel.split("/")
        if any(p in _IGNORED_DIRS or p.startswith(".") for p in parts):
            continue
        if not _match_include_glob(rel, include_glob):
            continue
        try:
            raw = await target.read_bytes(rel, max_bytes=_MAX_GREP_FILE_BYTES + 1)
        except OSError:
            continue
        if len(raw) > _MAX_GREP_FILE_BYTES or b"\x00" in raw[:4096]:
            continue
        text = raw.decode("utf-8", errors="replace")
        for idx, line in enumerate(text.splitlines(), start=1):
            m = rx.search(line)
            if m is None:
                continue
            matches.append({
                "path": rel,
                "line": idx,
                "column": m.start() + 1,
                "text": line[:400],
            })
            if len(matches) >= max_matches:
                return matches
    return matches


def _make_mkdir_handler(hub: ControlPlaneHub) -> Any:
    async def mkdir_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        rel_path = str(body.get("path", "")).strip()
        if not rel_path:
            return web.json_response({"error": "path is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            if isinstance(target, LocalTarget):
                resolved = target.sandbox.resolve(rel_path, write=True, must_exist=False)
                await asyncio.to_thread(resolved.mkdir, parents=True, exist_ok=True)
            elif isinstance(target, SSHTarget):
                remote = await target.validate_write_path(rel_path)
                res = await target.exec_command(["mkdir", "-p", "--", remote], timeout=15.0)
                if res.exit_code != 0:
                    return web.json_response({"error": res.stderr or "mkdir failed"}, status=400)
            else:
                return web.json_response({"error": "unsupported target for mkdir"}, status=400)
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "path": rel_path})

    return mkdir_handler


def _make_rename_handler(hub: ControlPlaneHub) -> Any:
    async def rename_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        src = str(body.get("src", "")).strip()
        dst = str(body.get("dst", "")).strip()
        if not src or not dst:
            return web.json_response({"error": "src and dst are required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            await target.move_path(src, dst)
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, FileNotFoundError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "src": src, "dst": dst})

    return rename_handler


def _make_delete_handler(hub: ControlPlaneHub) -> Any:
    async def delete_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        rel_path = str(body.get("path", "")).strip()
        recursive = bool(body.get("recursive", False))
        if not rel_path:
            return web.json_response({"error": "path is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            if recursive:
                if isinstance(target, LocalTarget):
                    resolved = target.sandbox.resolve(rel_path, write=True, must_exist=True)
                    if resolved == target.sandbox.root:
                        raise SandboxViolationError("cannot delete workspace root")
                    if resolved.is_dir():
                        await asyncio.to_thread(shutil.rmtree, resolved)
                    else:
                        await asyncio.to_thread(resolved.unlink)
                elif isinstance(target, SSHTarget):
                    remote = await target.validate_write_path(rel_path)
                    if remote == target.workspace:
                        raise SandboxViolationError("cannot delete workspace root")
                    res = await target.exec_command(["rm", "-rf", "--", remote], timeout=15.0)
                    if res.exit_code != 0:
                        return web.json_response({"error": res.stderr or "rm failed"}, status=400)
                else:
                    await target.delete_path(rel_path)
            else:
                await target.delete_path(rel_path)
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, FileNotFoundError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "path": rel_path})

    return delete_handler


def _make_grep_handler(hub: ControlPlaneHub) -> Any:
    async def grep_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        query = str(body.get("query", ""))
        if not query:
            return web.json_response({"error": "query is required"}, status=400)
        is_regex = bool(body.get("is_regex", False))
        case_sensitive = bool(body.get("case_sensitive", False))
        include_glob = str(body.get("include_glob", ""))
        max_matches = min(500, max(10, int(body.get("max_matches", 200) or 200)))
        try:
            rx = _compile_search_regex(query, is_regex=is_regex, case_sensitive=case_sensitive)
        except re.error as exc:
            return web.json_response({"error": f"invalid regex: {exc}"}, status=400)

        try:
            target = _get_target(hub, host_id)
            if isinstance(target, LocalTarget):
                matches = await asyncio.to_thread(
                    _grep_local, Path(target.workspace), rx, include_glob, max_matches
                )
            else:
                matches = await _grep_remote(target, rx, include_glob, max_matches)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"host_id": host_id, "matches": matches, "truncated": len(matches) >= max_matches})

    return grep_handler


def _make_replace_handler(hub: ControlPlaneHub) -> Any:
    async def replace_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        query = str(body.get("query", ""))
        replacement = body.get("replacement")
        if not query or not isinstance(replacement, str):
            return web.json_response({"error": "query and string replacement are required"}, status=400)
        is_regex = bool(body.get("is_regex", False))
        case_sensitive = bool(body.get("case_sensitive", False))
        include_glob = str(body.get("include_glob", ""))
        explicit_paths = body.get("paths")
        try:
            rx = _compile_search_regex(query, is_regex=is_regex, case_sensitive=case_sensitive)
        except re.error as exc:
            return web.json_response({"error": f"invalid regex: {exc}"}, status=400)

        try:
            target = _get_target(hub, host_id)
            if isinstance(explicit_paths, list) and explicit_paths:
                candidate_paths = [str(p) for p in explicit_paths if str(p).strip()]
            elif isinstance(target, LocalTarget):
                hits = await asyncio.to_thread(_grep_local, Path(target.workspace), rx, include_glob, 500)
                candidate_paths = list(dict.fromkeys(h["path"] for h in hits))
            else:
                hits = await _grep_remote(target, rx, include_glob, 500)
                candidate_paths = list(dict.fromkeys(h["path"] for h in hits))

            files_changed = 0
            total_replacements = 0
            for rel in candidate_paths:
                raw = await target.read_bytes(rel, max_bytes=_MAX_GREP_FILE_BYTES + 1)
                if len(raw) > _MAX_GREP_FILE_BYTES or b"\x00" in raw[:4096]:
                    continue
                text = raw.decode("utf-8", errors="replace")
                new_text, count = rx.subn(replacement, text)
                if count > 0 and new_text != text:
                    await target.write_bytes(rel, new_text.encode("utf-8"))
                    files_changed += 1
                    total_replacements += count
        except SandboxViolationError as exc:
            return web.json_response({"error": str(exc)}, status=403)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "files_changed": files_changed, "replacements": total_replacements})

    return replace_handler


def _local_tree_digest(root: Path) -> str:
    parts: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS and not d.startswith("."))
        try:
            st_dir = Path(dirpath).stat()
            parts.append(f"d:{dirpath}:{st_dir.st_mtime_ns}")
        except OSError:
            continue
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            full = Path(dirpath) / fname
            try:
                st = full.stat()
                parts.append(f"f:{fname}:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                continue
        if len(parts) > 8000:
            break
    return str(hash("|".join(parts)))


def _make_watch_ws_handler(hub: ControlPlaneHub) -> Any:
    async def watch_ws(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"

        async def _poll_loop() -> None:
            last_digest = ""
            while not ws.closed:
                try:
                    target = _get_target(hub, host_id)
                    if isinstance(target, LocalTarget):
                        digest = await asyncio.to_thread(_local_tree_digest, Path(target.workspace))
                        interval = 1.2
                    else:
                        res = await target.exec_command(["git", "status", "--porcelain"], timeout=8.0)
                        digest = res.stdout if res.exit_code == 0 else ""
                        interval = 3.5
                    if last_digest and digest != last_digest:
                        await ws.send_json({"type": "workspace.changed", "host_id": host_id})
                    last_digest = digest
                    await asyncio.sleep(interval)
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    await ws.send_json({"type": "workspace.error", "host_id": host_id, "error": str(exc)})
                    await asyncio.sleep(3.0)

        poller = asyncio.create_task(_poll_loop())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.CLOSE:
                    break
        finally:
            poller.cancel()
            await asyncio.gather(poller, return_exceptions=True)
        return ws

    return watch_ws
