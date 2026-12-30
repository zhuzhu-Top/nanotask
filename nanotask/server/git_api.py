"""Git Source Control & Worktree REST endpoints across LocalTarget and SSHTarget."""

from __future__ import annotations

import re
from typing import Any

from aiohttp import web

from nanotask.core import ExecutionTarget
from nanotask.server.hub import ControlPlaneHub

_AHEAD_BEHIND_RE = re.compile(r"\[(?:ahead (\d+))?(?:,\s*)?(?:behind (\d+))?\]")
_IGNORED_GIT_DIRS = frozenset({"node_modules", "__pycache__", ".venv", ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build"})


def register_git_routes(app: web.Application, hub: ControlPlaneHub) -> None:
    app.add_routes([
        web.get("/api/git/status", _make_status_handler(hub)),
        web.post("/api/git/stage", _make_stage_handler(hub)),
        web.post("/api/git/unstage", _make_unstage_handler(hub)),
        web.post("/api/git/commit", _make_commit_handler(hub)),
        web.get("/api/git/branches", _make_branches_handler(hub)),
        web.post("/api/git/checkout", _make_checkout_handler(hub)),
        web.get("/api/git/log", _make_log_handler(hub)),
        web.get("/api/git/worktrees", _make_worktrees_list_handler(hub)),
        web.post("/api/git/worktrees", _make_worktrees_add_handler(hub)),
        web.delete("/api/git/worktrees", _make_worktrees_remove_handler(hub)),
    ])


def _get_target(hub: ControlPlaneHub, host_id: str) -> ExecutionTarget:
    return hub.hosts.create_execution_target(host_id or "local")


def _parse_porcelain_v1(stdout: str) -> dict[str, Any]:
    branch = ""
    ahead = 0
    behind = 0
    staged: list[dict[str, str]] = []
    unstaged: list[dict[str, str]] = []
    untracked: list[dict[str, str]] = []

    for line in stdout.splitlines():
        if line.startswith("## "):
            hdr = line[3:]
            branch = hdr.split("...", 1)[0].split(" ", 1)[0].strip()
            m = _AHEAD_BEHIND_RE.search(hdr)
            if m:
                ahead = int(m.group(1) or 0)
                behind = int(m.group(2) or 0)
            continue
        if len(line) < 4:
            continue
        x, y = line[0], line[1]
        raw_path = line[3:].strip()
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip()
        path = raw_path.strip('"').replace("\\", "/")
        if path.endswith("/") or any(part in _IGNORED_GIT_DIRS for part in path.split("/")):
            continue
        if x == "?" and y == "?":
            untracked.append({"path": path, "status": "?"})
            continue
        if x not in {" ", "?"}:
            staged.append({"path": path, "status": x})
        if y not in {" ", "?"}:
            unstaged.append({"path": path, "status": y})

    return {
        "is_git_repo": True,
        "branch": branch,
        "ahead": ahead,
        "behind": behind,
        "staged": staged,
        "unstaged": unstaged,
        "untracked": untracked,
    }


def _make_status_handler(hub: ControlPlaneHub) -> Any:
    async def status_handler(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(["git", "status", "--porcelain", "-b", "-uall"], timeout=10.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({
                "host_id": host_id,
                "is_git_repo": False,
                "branch": "",
                "ahead": 0,
                "behind": 0,
                "staged": [],
                "unstaged": [],
                "untracked": [],
            })
        parsed = _parse_porcelain_v1(res.stdout)
        parsed["host_id"] = host_id
        return web.json_response(parsed)

    return status_handler


def _make_stage_handler(hub: ControlPlaneHub) -> Any:
    async def stage_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        paths = body.get("paths")
        try:
            target = _get_target(hub, host_id)
            cmd = ["git", "add", "--", *[str(p) for p in paths]] if isinstance(paths, list) and paths else ["git", "add", "-A"]
            res = await target.exec_command(cmd, timeout=15.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or res.stdout or "git add failed"}, status=400)
        return web.json_response({"ok": True})

    return stage_handler


def _make_unstage_handler(hub: ControlPlaneHub) -> Any:
    async def unstage_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        paths = body.get("paths")
        try:
            target = _get_target(hub, host_id)
            cmd = ["git", "reset", "HEAD", "--", *[str(p) for p in paths]] if isinstance(paths, list) and paths else ["git", "reset", "HEAD"]
            res = await target.exec_command(cmd, timeout=15.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or res.stdout or "git reset failed"}, status=400)
        return web.json_response({"ok": True})

    return unstage_handler


def _make_commit_handler(hub: ControlPlaneHub) -> Any:
    async def commit_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        message = str(body.get("message", "")).strip()
        if not message:
            return web.json_response({"error": "commit message is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(["git", "commit", "-m", message], timeout=20.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or res.stdout or "git commit failed"}, status=400)
        return web.json_response({"ok": True, "output": res.stdout.strip()})

    return commit_handler


def _make_branches_handler(hub: ControlPlaneHub) -> Any:
    async def branches_handler(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(
                ["git", "branch", "--format=%(HEAD)|%(refname:short)"], timeout=10.0
            )
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or "git branch failed"}, status=400)
        current = ""
        branches: list[dict[str, Any]] = []
        for line in res.stdout.splitlines():
            if "|" not in line:
                continue
            head, name = line.split("|", 1)
            is_cur = head.strip() == "*"
            clean = name.strip()
            if is_cur:
                current = clean
            branches.append({"name": clean, "current": is_cur})
        return web.json_response({"current": current, "branches": branches})

    return branches_handler


def _make_checkout_handler(hub: ControlPlaneHub) -> Any:
    async def checkout_handler(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        branch = str(body.get("branch", "")).strip()
        create = bool(body.get("create", False))
        if not branch:
            return web.json_response({"error": "branch is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            cmd = ["git", "checkout", "-b", branch] if create else ["git", "checkout", branch]
            res = await target.exec_command(cmd, timeout=15.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or res.stdout or "git checkout failed"}, status=400)
        return web.json_response({"ok": True, "branch": branch})

    return checkout_handler


def _make_log_handler(hub: ControlPlaneHub) -> Any:
    async def log_handler(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        limit = min(100, max(5, int(request.query.get("limit", "25") or "25")))
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(
                ["git", "log", f"-n{limit}", "--format=%H%x1f%h%x1f%an%x1f%ar%x1f%s"],
                timeout=10.0,
            )
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"commits": []})
        commits: list[dict[str, str]] = []
        for line in res.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) == 5:
                commits.append({
                    "hash": parts[0],
                    "short_hash": parts[1],
                    "author": parts[2],
                    "date": parts[3],
                    "subject": parts[4],
                })
        return web.json_response({"commits": commits})

    return log_handler


def _parse_worktrees(stdout: str) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in stdout.splitlines():
        if not line.strip():
            if cur.get("path"):
                items.append(cur)
            cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[9:].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[5:].strip()[:8]
        elif line.startswith("branch "):
            cur["branch"] = line[7:].strip().removeprefix("refs/heads/")
    if cur.get("path"):
        items.append(cur)
    return items


def _make_worktrees_list_handler(hub: ControlPlaneHub) -> Any:
    async def list_worktrees(request: web.Request) -> web.Response:
        host_id = request.query.get("host_id", "").strip() or hub.projection.snapshot.active_host_id or "local"
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(["git", "worktree", "list", "--porcelain"], timeout=10.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"worktrees": []})
        return web.json_response({"worktrees": _parse_worktrees(res.stdout)})

    return list_worktrees


def _make_worktrees_add_handler(hub: ControlPlaneHub) -> Any:
    async def add_worktree(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        wt_path = str(body.get("path", "")).strip()
        branch = str(body.get("branch", "")).strip()
        if not wt_path or not branch:
            return web.json_response({"error": "path and branch are required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            res = await target.exec_command(["git", "worktree", "add", "-b", branch, wt_path], timeout=20.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or res.stdout or "git worktree add failed"}, status=400)
        return web.json_response({"ok": True, "path": wt_path, "branch": branch})

    return add_worktree


def _make_worktrees_remove_handler(hub: ControlPlaneHub) -> Any:
    async def remove_worktree(request: web.Request) -> web.Response:
        body = await request.json()
        if not isinstance(body, dict):
            return web.json_response({"error": "JSON object required"}, status=400)
        host_id = str(body.get("host_id") or hub.projection.snapshot.active_host_id or "local")
        wt_path = str(body.get("path", "")).strip()
        force = bool(body.get("force", False))
        if not wt_path:
            return web.json_response({"error": "path is required"}, status=400)
        try:
            target = _get_target(hub, host_id)
            cmd = ["git", "worktree", "remove", "--force", wt_path] if force else ["git", "worktree", "remove", wt_path]
            res = await target.exec_command(cmd, timeout=20.0)
        except (KeyError, OSError) as exc:
            return web.json_response({"error": str(exc)}, status=400)
        if res.exit_code != 0:
            return web.json_response({"error": res.stderr or res.stdout or "git worktree remove failed"}, status=400)
        return web.json_response({"ok": True})

    return remove_worktree
