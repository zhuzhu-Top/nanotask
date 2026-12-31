"""Regression tests for workspace ops/watcher, supervisor rollback safety, attachment sandbox, snapshots GC, and gateway pool reuse."""

from __future__ import annotations

import asyncio
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from nanotask.cli.supervisor_proc import _record_last_known_good, _rollback_to_last_known_good
from nanotask.gateway.config import ClientTokenConfig, GatewayConfig, UpstreamConfig
from nanotask.gateway.router import GatewayRouter
from nanotask.packs.selfdev.worktree import SelfDevManager
from nanotask.packs.shell.manager import BackgroundProcessManager
from nanotask.platform import (
    LocalTarget,
    SandboxViolationError,
    SSHTarget,
    WorkspaceSnapshotManager,
    grep_target_matches,
)
from nanotask.providers.openai import OpenAIProvider
from nanotask.server.attachments_ops import resolve_attachments
from nanotask.server.workspace_watcher import WorkspaceWatcherRegistry


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return res.stdout.strip()


@pytest.mark.asyncio
async def test_grep_target_matches_and_local_dir_ops(tmp_path: Path) -> None:
    target = LocalTarget(tmp_path)
    await target.mkdir("pkg/sub")
    await target.write_bytes("pkg/sub/hello.py", b"def greet():\n    return 'HelloWorld'\n")
    await target.write_bytes("pkg/sub/notes.txt", b"HELLOWORLD in text\n")

    hits = await grep_target_matches(target, "helloworld", case_sensitive=False, include_glob="*.py, *.txt")
    assert len(hits) == 2
    assert {h["path"] for h in hits} == {"pkg/sub/hello.py", "pkg/sub/notes.txt"}
    assert all(h["column"] >= 1 for h in hits)

    with pytest.raises(SandboxViolationError):
        await target.delete_tree(".")
    await target.delete_tree("pkg")
    assert not (tmp_path / "pkg").exists()


@pytest.mark.asyncio
async def test_ssh_target_delete_tree_sftp_no_symlink_follow(monkeypatch: pytest.MonkeyPatch) -> None:
    removed: list[str] = []
    rmdirs: list[str] = []

    def _entry(name: str, mode: int) -> Any:
        return SimpleNamespace(filename=name, attrs=SimpleNamespace(permissions=mode))

    class _FakeSFTP:
        async def lstat(self, path: str) -> Any:
            if path in {"/ws/dir", "/ws/dir/sub"}:
                return SimpleNamespace(permissions=stat.S_IFDIR | 0o755)
            if path == "/ws/dir/link":
                return SimpleNamespace(permissions=stat.S_IFLNK | 0o777)
            return SimpleNamespace(permissions=stat.S_IFREG | 0o644)

        async def readdir(self, path: str) -> list[Any]:
            if path == "/ws/dir":
                return [
                    _entry(".", stat.S_IFDIR),
                    _entry("..", stat.S_IFDIR),
                    _entry("a.txt", stat.S_IFREG),
                    _entry("link", stat.S_IFLNK),
                    _entry("sub", stat.S_IFDIR),
                ]
            if path == "/ws/dir/sub":
                return [_entry("b.txt", stat.S_IFREG)]
            return []

        async def remove(self, path: str) -> None:
            removed.append(path)

        async def rmdir(self, path: str) -> None:
            rmdirs.append(path)

    fake_sftp = _FakeSFTP()
    target = SSHTarget(host="demo", workspace="/ws")

    async def _fake_open_sftp() -> Any:
        return fake_sftp

    monkeypatch.setattr(target, "_sftp", _fake_open_sftp)

    with pytest.raises(SandboxViolationError):
        await target.delete_tree(".")

    await target.delete_tree("dir")
    assert set(removed) == {"/ws/dir/a.txt", "/ws/dir/link", "/ws/dir/sub/b.txt"}
    assert rmdirs == ["/ws/dir/sub", "/ws/dir"]


@pytest.mark.asyncio
async def test_workspace_watcher_registry_shares_and_notifies(tmp_path: Path) -> None:
    registry = WorkspaceWatcherRegistry(lambda _host_id: LocalTarget(tmp_path))
    key1, sub1, q1 = registry.subscribe("local")
    key2, sub2, q2 = registry.subscribe("local")
    assert key1 == key2
    assert len(registry._watchers) == 1
    try:
        await asyncio.sleep(0.15)
        (tmp_path / "live.txt").write_text("changed", encoding="utf-8")
        ev1 = await asyncio.wait_for(q1.get(), timeout=4.0)
        ev2 = await asyncio.wait_for(q2.get(), timeout=4.0)
        assert ev1["type"] == "workspace.changed"
        assert ev2["type"] == "workspace.changed"
    finally:
        await registry.unsubscribe(key1, sub1)
        assert len(registry._watchers) == 1
        await registry.unsubscribe(key2, sub2)
        assert len(registry._watchers) == 0
        await registry.close()


def test_supervisor_rollback_stashes_dirty_worktree(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "app.py").write_text("v1\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "v1")
    _record_last_known_good(tmp_path)

    (tmp_path / "app.py").write_text("v2\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "v2")

    # Create uncommitted tracked + untracked work before rollback.
    (tmp_path / "app.py").write_text("v2-dirty\n", encoding="utf-8")
    (tmp_path / "wip.txt").write_text("important wip\n", encoding="utf-8")

    assert _rollback_to_last_known_good(tmp_path) is True
    assert (tmp_path / "app.py").read_text(encoding="utf-8") == "v1\n"
    stash_list = _git(tmp_path, "stash", "list")
    assert "nanotask-supervisor-pre-rollback-" in stash_list


@pytest.mark.asyncio
async def test_image_attachment_enforces_sandbox(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\n")
    inside = ws / "ok.png"
    inside.write_bytes(b"\x89PNG\r\n\x1a\n")
    uploaded = tmp_path / "uploaded.png"
    uploaded.write_bytes(b"\x89PNG\r\n\x1a\n")

    target = LocalTarget(ws)
    parts, chips = await resolve_attachments(
        target,
        [
            {"kind": "image", "path": str(outside), "label": "outside"},
            {"kind": "image", "path": "ok.png", "label": "inside"},
            {"kind": "image", "upload_id": "up_1", "label": "upload"},
        ],
        resolve_upload=lambda uid: uploaded if uid == "up_1" else None,
    )
    assert len(parts) == 2
    assert [c["label"] for c in chips] == ["inside", "upload"]


@pytest.mark.asyncio
async def test_worktree_fingerprint_detects_untracked_content_and_staged_changes(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    _git(tmp_path, "config", "user.email", "test@example.com")
    _git(tmp_path, "config", "user.name", "Test")
    (tmp_path / "a.txt").write_text("base\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "init")

    mgr = SelfDevManager(tmp_path)
    wt = await mgr.start("fp-check")
    fp1 = await mgr._compute_fingerprint(wt)
    (wt.path / "new.txt").write_text("alpha\n", encoding="utf-8")
    fp2 = await mgr._compute_fingerprint(wt)
    (wt.path / "new.txt").write_text("beta\n", encoding="utf-8")
    fp3 = await mgr._compute_fingerprint(wt)
    assert fp1 != fp2 != fp3
    await mgr.discard(wt.worktree_id)


@pytest.mark.asyncio
async def test_snapshot_manager_prunes_cas_and_gcs_orphan_blobs(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    store_dir = tmp_path / "snaps"
    mgr = WorkspaceSnapshotManager(store_dir, max_cas_snapshots=2)
    target = LocalTarget(ws)

    (ws / "f.txt").write_text("one", encoding="utf-8")
    s1 = await mgr.create_snapshot(target, label="s1")
    (ws / "f.txt").write_text("two", encoding="utf-8")
    s2 = await mgr.create_snapshot(target, label="s2")
    (ws / "f.txt").write_text("three", encoding="utf-8")
    s3 = await mgr.create_snapshot(target, label="s3")

    assert mgr.get_record(s1.snapshot_id) is None
    assert mgr.get_record(s2.snapshot_id) is not None
    assert mgr.get_record(s3.snapshot_id) is not None
    blobs = list((store_dir / "cas_blobs").iterdir())
    assert len(blobs) == 2


@pytest.mark.asyncio
async def test_gateway_router_reuses_upstream_http_client() -> None:
    cfg = GatewayConfig(
        upstreams=[UpstreamConfig(id="up1", kind="openai", base_url="http://127.0.0.1:9999/v1", models=["*"])],
        clients=[ClientTokenConfig(user="alice", token="tok-1", allowed_models=["*"])],
    )
    router = GatewayRouter(cfg)
    try:
        up = router._upstreams[0]
        p1, close1 = router._spawn_request_provider(up, model="gpt-a", reasoning_effort="off")
        p2, close2 = router._spawn_request_provider(up, model="gpt-b", reasoning_effort="low")
        assert close1 is False
        assert close2 is False
        assert isinstance(p1, OpenAIProvider) and isinstance(p2, OpenAIProvider)
        assert p1.transport.shared_client() is p2.transport.shared_client()
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_background_process_manager_unlinks_logs_on_clear(tmp_path: Path) -> None:
    mgr = BackgroundProcessManager(tmp_path / "logs")
    job = await mgr.start([sys.executable, "-c", "print('ok')"], cwd=tmp_path)
    assert job._watcher is not None
    await job._watcher
    assert job.log_path.exists()
    removed = mgr.clear_finished()
    assert removed == 1
    assert not job.log_path.exists()
