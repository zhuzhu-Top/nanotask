"""Workspace snapshot preview, time-machine restore, and undo HTTP endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aiohttp import web

from nanotask.core import ExecutionTarget, new_id
from nanotask.server.hub import ControlPlaneHub
from nanotask.storage import SQLiteStore


def register_snapshot_routes(app: web.Application, hub: ControlPlaneHub) -> None:
    app.add_routes([
        web.get("/api/workspace/snapshots/preview", _make_snapshot_preview_handler(hub)),
        web.post("/api/workspace/snapshots/restore", _make_snapshot_restore_handler(hub)),
        web.post("/api/workspace/snapshots/restore-files", _make_snapshot_restore_files_handler(hub)),
        web.post("/api/workspace/snapshots/undo", _make_snapshot_undo_handler(hub)),
    ])


def _target_for_snapshot(hub: ControlPlaneHub, host_id: str, snapshot_id: str) -> ExecutionTarget:
    """Resolve snapshot target using the snapshot's original workspace if still present."""
    rec = hub.snapshots.get_record(snapshot_id)
    if rec is not None and rec.workspace:
        if rec.host_id == "local":
            orig = Path(rec.workspace)
            if orig.is_dir():
                return hub.hosts.create_execution_target("local", workspace=str(orig))
        else:
            try:
                return hub.hosts.create_execution_target(rec.host_id, workspace=rec.workspace)
            except KeyError:
                pass
    return hub.hosts.create_execution_target(host_id or "local")


def _make_snapshot_preview_handler(hub: ControlPlaneHub) -> Any:
    async def preview_handler(request: web.Request) -> web.Response:
        snapshot_id = request.query.get("snapshot_id", "").strip()
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        if not snapshot_id:
            return web.json_response({"error": "snapshot_id is required"}, status=400)
        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            preview = await hub.snapshots.preview_restore(target, snapshot_id)
            return web.json_response({
                "snapshot_id": preview.snapshot_id,
                "backend": preview.backend,
                "files": [
                    {
                        "path": f.path,
                        "action": f.action,
                        "added": f.added,
                        "removed": f.removed,
                    }
                    for f in preview.files
                ],
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return preview_handler


def _make_snapshot_restore_handler(hub: ControlPlaneHub) -> Any:
    async def restore_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        snapshot_id = str(body.get("snapshot_id", "")).strip()
        run_id = str(body.get("run_id", "")).strip()
        mode = str(body.get("mode", "files_and_chat")).strip()
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        if not snapshot_id:
            return web.json_response({"error": "snapshot_id is required"}, status=400)

        run_view = hub.projection.snapshot.runs.get(run_id) if run_id else None
        prompt_to_refill = run_view.user_prompt if run_view is not None else ""
        thread_id = run_view.thread_id if run_view is not None else ""

        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            outcome = await hub.snapshots.restore_snapshot(target, snapshot_id)
            if run_view is not None and thread_id:
                if mode == "files_and_chat":
                    removed_ids = hub.projection.truncate_thread_from_run(thread_id, run_id)
                    if removed_ids and isinstance(hub.harness.store, SQLiteStore):
                        await hub.harness.store.delete_runs(removed_ids)
                elif mode == "fork_and_files":
                    hub.projection.fork_thread_before_run(
                        thread_id, run_id, new_thread_id=new_id("thread")
                    )

            label = prompt_to_refill[:48] if prompt_to_refill else snapshot_id
            hub.projection.set_last_undo(outcome.undo_snapshot_id, f"Restored before: {label}")
            await hub.broadcast_snapshot()
            return web.json_response({
                "ok": True,
                "backend": outcome.backend,
                "undo_snapshot_id": outcome.undo_snapshot_id,
                "prompt_to_refill": prompt_to_refill if mode in {"files_and_chat", "fork_and_files"} else "",
                "modified": outcome.modified_count,
                "restored": outcome.restored_count,
                "deleted": outcome.deleted_count,
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return restore_handler


def _make_snapshot_restore_files_handler(hub: ControlPlaneHub) -> Any:
    async def restore_files_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        snapshot_id = str(body.get("snapshot_id", "")).strip()
        paths = body.get("paths")
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        if not snapshot_id or not isinstance(paths, list) or not paths:
            return web.json_response({"error": "snapshot_id and non-empty paths list are required"}, status=400)
        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            outcome = await hub.snapshots.restore_snapshot_paths(
                target, snapshot_id, [str(p) for p in paths]
            )
            hub.projection.set_last_undo(
                outcome.undo_snapshot_id, f"Reverted {len(paths)} file(s) from task"
            )
            await hub.broadcast_snapshot()
            return web.json_response({
                "ok": True,
                "undo_snapshot_id": outcome.undo_snapshot_id,
                "modified": outcome.modified_count,
                "restored": outcome.restored_count,
                "deleted": outcome.deleted_count,
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return restore_files_handler


def _make_snapshot_undo_handler(hub: ControlPlaneHub) -> Any:
    async def undo_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        snapshot_id = str(body.get("snapshot_id") or hub.projection.snapshot.last_undo_snapshot_id).strip()
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        if not snapshot_id:
            return web.json_response({"error": "no undo snapshot available"}, status=400)
        try:
            target = _target_for_snapshot(hub, host_id, snapshot_id)
            outcome = await hub.snapshots.restore_snapshot(target, snapshot_id)
            hub.projection.set_last_undo("", "")
            await hub.broadcast_snapshot()
            return web.json_response({
                "ok": True,
                "backend": outcome.backend,
                "modified": outcome.modified_count,
                "restored": outcome.restored_count,
                "deleted": outcome.deleted_count,
            })
        except (KeyError, OSError, RuntimeError) as exc:
            return web.json_response({"error": str(exc)}, status=400)

    return undo_handler
