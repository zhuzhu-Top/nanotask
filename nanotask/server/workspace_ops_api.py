"""Workspace CRUD, multi-file grep/replace, and live workspace watcher WebSocket."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from aiohttp import WSMsgType, web

from nanotask.core import ExecutionTarget
from nanotask.platform import LocalTarget, SandboxViolationError, SSHTarget, grep_target_matches
from nanotask.server.hub import ControlPlaneHub
from nanotask.server.workspace_watcher import WorkspaceWatcherRegistry

_MAX_GREP_FILE_BYTES = 512_000


def register_workspace_ops_routes(app: web.Application, hub: ControlPlaneHub) -> None:
    watchers = WorkspaceWatcherRegistry(lambda host_id: _get_target(hub, host_id))

    async def _cleanup_watchers(_app: web.Application) -> None:
        await watchers.close()

    app.on_cleanup.append(_cleanup_watchers)
    app.add_routes([
        web.post("/api/workspace/mkdir", _make_mkdir_handler(hub)),
        web.post("/api/workspace/rename", _make_rename_handler(hub)),
        web.post("/api/workspace/delete", _make_delete_handler(hub)),
        web.post("/api/workspace/grep", _make_grep_handler(hub)),
        web.post("/api/workspace/replace", _make_replace_handler(hub)),
        web.get("/ws/workspace-watch", _make_watch_ws_handler(hub, watchers)),
    ])


def _get_target(hub: ControlPlaneHub, host_id: str) -> ExecutionTarget:
    return hub.hosts.create_execution_target(host_id or "local")


def _compile_search_regex(
    query: str, *, is_regex: bool, case_sensitive: bool
) -> re.Pattern[str]:
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = query if is_regex else re.escape(query)
    return re.compile(pattern, flags)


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
            if isinstance(target, (LocalTarget, SSHTarget)):
                await target.mkdir(rel_path)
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
                if isinstance(target, (LocalTarget, SSHTarget)):
                    await target.delete_tree(rel_path)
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
            _compile_search_regex(query, is_regex=is_regex, case_sensitive=case_sensitive)
        except re.error as exc:
            return web.json_response({"error": f"invalid regex: {exc}"}, status=400)

        try:
            target = _get_target(hub, host_id)
            matches = await grep_target_matches(
                target,
                query,
                is_regex=is_regex,
                case_sensitive=case_sensitive,
                include_glob=include_glob,
                max_matches=max_matches,
            )
        except (KeyError, OSError, ValueError) as exc:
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
            else:
                hits = await grep_target_matches(
                    target,
                    query,
                    is_regex=is_regex,
                    case_sensitive=case_sensitive,
                    include_glob=include_glob,
                    max_matches=500,
                )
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
        except (KeyError, OSError, ValueError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"ok": True, "files_changed": files_changed, "replacements": total_replacements})

    return replace_handler


def _make_watch_ws_handler(hub: ControlPlaneHub, watchers: WorkspaceWatcherRegistry) -> Any:
    async def watch_ws(request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse(heartbeat=25.0)
        await ws.prepare(request)
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        try:
            key, sub_id, queue = watchers.subscribe(host_id)
        except Exception as exc:
            await ws.send_json({"type": "workspace.error", "host_id": host_id, "error": str(exc)})
            await ws.close()
            return ws

        async def _forward_loop() -> None:
            while not ws.closed:
                try:
                    event = await queue.get()
                    await ws.send_json(event)
                except asyncio.CancelledError:
                    return

        forwarder = asyncio.create_task(_forward_loop())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.CLOSE:
                    break
        finally:
            forwarder.cancel()
            await asyncio.gather(forwarder, return_exceptions=True)
            await watchers.unsubscribe(key, sub_id)
        return ws

    return watch_ws
