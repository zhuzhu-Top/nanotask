"""Tests for IDE workspace CRUD, grep/replace, and Git source-control endpoints."""

from __future__ import annotations

import subprocess
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from nanotask import (
    HarnessBuilder,
    HostConfig,
    HostRegistry,
    LocalTarget,
    ProviderResponse,
    ReplayProvider,
)
from nanotask.server import ControlPlaneHub, create_web_app


def _make_git_hub(repo: Path) -> ControlPlaneHub:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "t@t.dev"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True, capture_output=True)
    (repo / "src").mkdir()
    (repo / "src" / "alpha.py").write_text("def greet():\n    return 'hello world'\n", encoding="utf-8")
    (repo / "src" / "beta.py").write_text("msg = 'hello again'\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True, capture_output=True)

    hosts = HostRegistry(
        [HostConfig(id="local", mode="local", workspace=str(repo))],
        discover_ssh_config=False,
    )
    harness = (
        HarnessBuilder(target=LocalTarget(repo))
        .with_provider(ReplayProvider([ProviderResponse(text="ok")]))
        .build()
    )
    return ControlPlaneHub(harness=harness, hosts=hosts)


async def test_workspace_crud_grep_and_replace(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    app, _ = create_web_app(_make_git_hub(repo))

    async with TestClient(TestServer(app)) as client:
        # 1. mkdir + write + rename + delete
        r_mk = await client.post("/api/workspace/mkdir", json={"host_id": "local", "path": "src/nested"})
        assert r_mk.status == 200
        assert (repo / "src" / "nested").is_dir()

        r_w = await client.post(
            "/api/workspace/file",
            json={"host_id": "local", "path": "src/nested/tmp.py", "content": "x = 1\n"},
        )
        assert r_w.status == 200

        r_ren = await client.post(
            "/api/workspace/rename",
            json={"host_id": "local", "src": "src/nested/tmp.py", "dst": "src/nested/renamed.py"},
        )
        assert r_ren.status == 200
        assert (repo / "src" / "nested" / "renamed.py").is_file()

        # Sandbox rejects deleting workspace root or escaping
        r_bad_del = await client.post(
            "/api/workspace/delete",
            json={"host_id": "local", "path": ".", "recursive": True},
        )
        assert r_bad_del.status == 403

        r_del = await client.post(
            "/api/workspace/delete",
            json={"host_id": "local", "path": "src/nested", "recursive": True},
        )
        assert r_del.status == 200
        assert not (repo / "src" / "nested").exists()

        # 2. grep + replace
        r_grep = await client.post(
            "/api/workspace/grep",
            json={"host_id": "local", "query": "hello", "include_glob": "*.py"},
        )
        assert r_grep.status == 200
        grep_data = await r_grep.json()
        assert len(grep_data["matches"]) == 2

        r_rep = await client.post(
            "/api/workspace/replace",
            json={
                "host_id": "local",
                "query": "hello",
                "replacement": "hi",
                "include_glob": "*.py",
            },
        )
        assert r_rep.status == 200
        rep_data = await r_rep.json()
        assert rep_data["files_changed"] == 2
        assert rep_data["replacements"] == 2
        assert "hi world" in (repo / "src" / "alpha.py").read_text(encoding="utf-8")


async def test_git_source_control_and_worktree_endpoints(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    app, _ = create_web_app(_make_git_hub(repo))

    async with TestClient(TestServer(app)) as client:
        (repo / "src" / "alpha.py").write_text("def greet():\n    return 'updated'\n", encoding="utf-8")
        (repo / "new_note.txt").write_text("notes\n", encoding="utf-8")

        r_st = await client.get("/api/git/status?host_id=local")
        assert r_st.status == 200
        st = await r_st.json()
        assert st["is_git_repo"] is True
        assert any(e["path"] == "src/alpha.py" for e in st["unstaged"])
        assert any(e["path"] == "new_note.txt" for e in st["untracked"])

        r_stage = await client.post("/api/git/stage", json={"host_id": "local", "paths": ["src/alpha.py"]})
        assert r_stage.status == 200

        r_st2 = await client.get("/api/git/status?host_id=local")
        st2 = await r_st2.json()
        assert any(e["path"] == "src/alpha.py" for e in st2["staged"])

        r_unstage = await client.post("/api/git/unstage", json={"host_id": "local", "paths": ["src/alpha.py"]})
        assert r_unstage.status == 200

        await client.post("/api/git/stage", json={"host_id": "local", "paths": []})
        r_commit = await client.post(
            "/api/git/commit",
            json={"host_id": "local", "message": "update alpha and add note"},
        )
        assert r_commit.status == 200

        r_log = await client.get("/api/git/log?host_id=local&limit=5")
        commits = (await r_log.json())["commits"]
        assert commits[0]["subject"] == "update alpha and add note"

        r_co = await client.post(
            "/api/git/checkout",
            json={"host_id": "local", "branch": "feat/ide", "create": True},
        )
        assert r_co.status == 200
        r_br = await client.get("/api/git/branches?host_id=local")
        assert (await r_br.json())["current"] == "feat/ide"

        wt_dir = tmp_path / "wt-test"
        r_wt_add = await client.post(
            "/api/git/worktrees",
            json={"host_id": "local", "path": str(wt_dir), "branch": "wt/branch"},
        )
        assert r_wt_add.status == 200
        assert wt_dir.is_dir()

        r_wt_list = await client.get("/api/git/worktrees?host_id=local")
        assert len((await r_wt_list.json())["worktrees"]) == 2

        r_wt_del = await client.delete(
            "/api/git/worktrees",
            json={"host_id": "local", "path": str(wt_dir)},
        )
        assert r_wt_del.status == 200


async def test_run_scoped_changes_audit_and_selective_restore(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    hub = _make_git_hub(repo)
    target = LocalTarget(repo)

    # Pre-existing dirty file before any AI task
    (repo / "dirty_before.txt").write_text("user work\n", encoding="utf-8")

    # Task 1 snapshot + edits src/alpha.py
    snap1 = await hub.snapshots.create_snapshot(target, host_id="local", label="task1")
    hub.projection.register_run(
        "run_t1", thread_id="th_1", host_id="local", model="m", prompt="Task 1", checkpoint_snapshot_id=snap1.snapshot_id
    )
    (repo / "src" / "alpha.py").write_text("def greet():\n    return 'from task 1'\n", encoding="utf-8")

    # Task 2 snapshot + edits src/beta.py (must NOT include dirty_before.txt or src/alpha.py!)
    snap2 = await hub.snapshots.create_snapshot(target, host_id="local", label="task2")
    hub.projection.register_run(
        "run_t2", thread_id="th_1", host_id="local", model="m", prompt="Task 2", checkpoint_snapshot_id=snap2.snapshot_id
    )
    (repo / "src" / "beta.py").write_text("msg = 'from task 2'\n", encoding="utf-8")

    app, _ = create_web_app(hub)
    async with TestClient(TestServer(app)) as client:
        # Task 1 scoped diff only contains src/alpha.py (not beta.py, not dirty_before.txt)
        r_c1 = await client.get("/api/workspace/changes?host_id=local&run_id=run_t1")
        assert r_c1.status == 200
        c1 = await r_c1.json()
        assert [f["path"] for f in c1["files"]] == ["src/alpha.py"]

        # Task 2 scoped diff only contains src/beta.py
        r_c2 = await client.get("/api/workspace/changes?host_id=local&run_id=run_t2")
        assert r_c2.status == 200
        c2 = await r_c2.json()
        assert [f["path"] for f in c2["files"]] == ["src/beta.py"]

        # Selective restore of Task 2's file reverts beta.py while preserving Task 1 & user work!
        r_rf = await client.post(
            "/api/workspace/snapshots/restore-files",
            json={"host_id": "local", "snapshot_id": snap2.snapshot_id, "paths": ["src/beta.py"]},
        )
        assert r_rf.status == 200
        assert "hello again" in (repo / "src" / "beta.py").read_text(encoding="utf-8")
        assert "from task 1" in (repo / "src" / "alpha.py").read_text(encoding="utf-8")
        assert (repo / "dirty_before.txt").read_text(encoding="utf-8") == "user work\n"

        r_health = await client.get("/api/health")
        assert r_health.status == 200
        h_data = await r_health.json()
        assert str(h_data.get("boot_id", "")).startswith("boot_")
