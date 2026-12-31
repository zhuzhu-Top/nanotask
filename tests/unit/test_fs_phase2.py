from __future__ import annotations

import asyncio
import re
import shlex
import shutil
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from nanotask.core import CancellationToken, RunCancelledError, RunState, ToolContext, ToolRegistry
from nanotask.core.protocols import CommandResult
from nanotask.packs.fs import FsPack, PatchApplyError
from nanotask.packs.fs.apply import apply_patch
from nanotask.packs.fs.patch import parse_codex_patch
from nanotask.platform.grep import grep_target_matches
from nanotask.platform.sandbox import SandboxViolationError
from nanotask.platform.target import LocalTarget, SSHTarget


class _Registrar:
    def __init__(self) -> None:
        self.registry = ToolRegistry()
        self.add_tool = self.registry.register


def _patch(*body: str) -> str:
    return "\n".join(("*** Begin Patch", *body, "*** End Patch", ""))


def _symlink(path: Path, destination: Path) -> None:
    try:
        path.symlink_to(destination, target_is_directory=destination.is_dir())
    except OSError:
        pytest.skip("symlink creation is unavailable")


async def test_codex_multi_file_tool_with_artifacts(tmp_path: Path) -> None:
    (tmp_path / "update.txt").write_bytes(b"first\r\nanchor\r\nold\r\nlast\r\nold\r\n")
    (tmp_path / "move.txt").write_bytes(b"before\n")
    (tmp_path / "remove.txt").write_bytes(b"removed\n")
    (tmp_path / "pure-move.txt").write_bytes(b"keep")
    registrar = _Registrar()
    FsPack(LocalTarget(tmp_path)).register(registrar)  # type: ignore[arg-type]
    tool = registrar.registry.get("apply_patch")
    assert tool is not None and tool.spec.parameters["required"] == ["patch"]
    state = RunState()
    context = ToolContext(state.run_id, 1, "patch-1", CancellationToken(), state)
    result = await tool.execute({"patch": _patch(
        "*** Add File: dir/new.txt", "+new", "+", "+*** End Patch",
        "*** Update File: update.txt", "@@ anchor", " last", "-old", "+end", "*** End of File",
        "*** Delete File: remove.txt",
        "*** Update File: move.txt", "*** Move to: moved/path with spaces.txt", "@@", "-before", "+after",
        "*** Update File: pure-move.txt", "*** Move to: renamed.txt",
    )}, context)
    assert not result.is_error, result.plain_text()
    assert result.call_id == "patch-1"
    assert (tmp_path / "dir/new.txt").read_bytes() == b"new\n\n*** End Patch\n"
    assert (tmp_path / "update.txt").read_bytes() == b"first\r\nanchor\r\nold\r\nlast\r\nend\r\n"
    assert (tmp_path / "moved/path with spaces.txt").read_bytes() == b"after\n"
    assert (tmp_path / "renamed.txt").read_bytes() == b"keep"
    assert not any((tmp_path / name).exists() for name in ("remove.txt", "move.txt", "pure-move.txt"))
    assert [(a.kind, a.path, a.data["operation"]) for a in result.artifacts] == [
        ("diff", "dir/new.txt", "add"), ("diff", "update.txt", "update"),
        ("diff", "remove.txt", "delete"), ("diff", "moved/path with spaces.txt", "move"),
        ("diff", "renamed.txt", "move"),
    ]
    assert "-removed" in result.artifacts[2].data["diff"]
    assert "--- /dev/null" in result.artifacts[0].data["diff"]
    assert "+++ /dev/null" in result.artifacts[2].data["diff"]
    assert "rename from move.txt" in result.artifacts[3].data["diff"]
    assert "+++ b/moved/path with spaces.txt" in result.artifacts[3].data["diff"]


@pytest.mark.parametrize("body", [
    ("*** Update File: existing.txt", "@@", "-not present", "+no"),
    ("*** Update File: existing.txt", "@@", "-same", "+ambiguous"),
    ("*** Add File: existing.txt", "+no"),
    ("*** Delete File: missing.txt",),
    ("*** Delete File: directory",),
    ("*** Update File: existing.txt", "*** Move to: occupied.txt"),
    ("*** Update File: existing.txt", "*** Move to: ../outside.txt"),
    ("*** Add File: existing.txt/child", "+no"),
    ("*** Add File: ./created.txt/child", "+no"),
    ("*** Add File: ./created.txt", "+no"),
    ("*** Add File: .git/path", "+no"),
    ("*** Add File: invalid.txt", "missing prefix"),
    ("*** Update File: existing.txt", "@@", "-same", "+no", "*** End of File", "@@", "+later"),
])
async def test_preflight_failure_leaves_all_files_unchanged(tmp_path: Path, body: tuple[str, ...]) -> None:
    (tmp_path / "existing.txt").write_bytes(b"same\nother\nsame\n")
    (tmp_path / "occupied.txt").touch()
    (tmp_path / "directory").mkdir()
    result = await apply_patch(LocalTarget(tmp_path), _patch("*** Add File: created.txt", "+yes", *body), None)
    assert result.is_error and "preflight" in result.plain_text()
    assert not result.artifacts
    assert not (tmp_path / "created.txt").exists()
    assert (tmp_path / "existing.txt").read_bytes() == b"same\nother\nsame\n"


@pytest.mark.parametrize("path", ["../outside", "/abs", "C:drive", r"C:\abs", r"\\server\share", "a\x00b"])
def test_codex_rejects_unsafe_paths(path: str) -> None:
    with pytest.raises(PatchApplyError, match="workspace-relative"):
        parse_codex_patch(_patch(f"*** Add File: {path}", "+no"))


async def test_apply_patch_requires_envelope(tmp_path: Path) -> None:
    result = await apply_patch(LocalTarget(tmp_path), "@@\n-old\n+new", None)
    assert result.is_error
    assert not list(tmp_path.iterdir())


async def test_preflight_rejects_symlink_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    _symlink(workspace / "alias", tmp_path)
    result = await apply_patch(LocalTarget(workspace, allow_outside_read=True), _patch(
        "*** Add File: created.txt", "+ok", "*** Add File: alias/escaped.txt", "+no",
    ), None)
    assert result.is_error and not list(tmp_path.glob("*.txt"))
    assert not (workspace / "created.txt").exists()


@pytest.mark.parametrize("force_fallback", [pytest.param(False, marks=pytest.mark.integration), True])
async def test_grep_root_glob_and_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, force_fallback: bool) -> None:
    if not force_fallback and not shutil.which("rg"):
        pytest.skip("ripgrep is not installed")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "a.txt").write_bytes(b"skip\r\n--look\r\n--look again\r\n")
    (sub / "b.txt").write_bytes(b"--look elsewhere\n")
    (sub / "not.txt").write_bytes(b"\0--look\n")
    (sub / "skip.py").write_bytes(b"--look\n")
    (sub / ".git").mkdir()
    (sub / ".git/inside.txt").write_bytes(b"git-only\n")
    (tmp_path / "outside.txt").write_bytes(b"--look\n")
    target = LocalTarget(tmp_path)
    if force_fallback:
        monkeypatch.setattr(target, "exec_command", AsyncMock(side_effect=FileNotFoundError("rg")))
    hits = await grep_target_matches(target, "--look", is_regex=True, case_sensitive=True, include_glob="*.txt", max_matches=2, root="sub")
    assert [(h["path"], h["line"], h["text"]) for h in hits] == [
        ("sub/a.txt", 2, "--look"),
        ("sub/a.txt", 3, "--look again"),
    ]
    assert await grep_target_matches(target, "git-only", root="sub") == []
    assert await grep_target_matches(target, "nonexistent", root="sub") == []
    with pytest.raises(ValueError, match="positive"):
        await grep_target_matches(target, "a", max_matches=0)


async def test_fs_pack_excludes_grep_glob_and_supports_single_file_ide_search(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    file = sub / "a.txt"
    file.write_text("no\nneedle\n", encoding="utf-8")
    git = sub / ".git"
    git.mkdir()
    (git / "config").write_text("needle", encoding="utf-8")
    target = LocalTarget(tmp_path)
    assert await grep_target_matches(target, "needle", root=str(file)) == [
        {"path": "sub/a.txt", "line": 2, "column": 1, "text": "needle"}
    ]
    with pytest.raises(SandboxViolationError, match=r"\.git"):
        await grep_target_matches(target, "needle", root=str(git / "config"))

    registrar = _Registrar()
    FsPack(target).register(registrar)  # type: ignore[arg-type]
    assert registrar.registry.get("grep") is None
    assert registrar.registry.get("glob") is None
    assert registrar.registry.get("read") is not None
    assert registrar.registry.get("list_dir") is not None


@pytest.mark.parametrize("python_fallback", [pytest.param(False, marks=pytest.mark.integration), True])
async def test_grep_does_not_search_outside_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, python_fallback: bool,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"not in workspace\n")
    _symlink(workspace / "outside.txt", outside)
    _symlink(workspace / "outside-dir", tmp_path)
    target = LocalTarget(workspace, allow_outside_read=True)
    if python_fallback:
        monkeypatch.setattr(target, "exec_command", AsyncMock(side_effect=FileNotFoundError("rg")))
    with pytest.raises(SandboxViolationError):
        await grep_target_matches(target, "not in workspace", root="outside-dir")
    assert await grep_target_matches(target, "not in workspace") == []


async def test_ssh_grep_uses_rg_json_fast_path_and_enforces_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import stat as stat_mod
    from types import SimpleNamespace

    target = SSHTarget("test", "/workspace")
    fake_sftp = SimpleNamespace(
        lstat=AsyncMock(return_value=SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)),
    )
    monkeypatch.setattr(target, "open_sftp", AsyncMock(return_value=fake_sftp))
    rg_line = json.dumps({
        "type": "match",
        "data": {
            "path": {"text": "./a.txt"},
            "lines": {"text": "--grep!\n"},
            "line_number": 1,
        },
    })
    ssh = AsyncMock(return_value=CommandResult(0, rg_line + "\n", ""))
    monkeypatch.setattr(target, "_ssh_exec", ssh)
    hits = await grep_target_matches(target, "--grep!", is_regex=True, case_sensitive=True, include_glob="*.txt", root="sub with space")
    assert hits == [{"path": "sub with space/a.txt", "line": 1, "column": 1, "text": "--grep!"}]
    assert ssh.await_args is not None
    assert ssh.await_args.args[0] == "sh -s"
    stdin_data = ssh.await_args.kwargs["stdin_data"]
    assert isinstance(stdin_data, bytes)
    command = shlex.split(stdin_data.decode("utf-8"))
    assert command[:5] == ["cd", "/workspace/sub with space", "&&", "rg", "--json"]
    with pytest.raises(SandboxViolationError):
        await grep_target_matches(target, "anything", root="../outside")
    with pytest.raises(SandboxViolationError):
        await grep_target_matches(target, "anything", root=".git/config")
    with pytest.raises(re.error):
        await grep_target_matches(target, "[", is_regex=True)
    assert ssh.await_count == 1


async def test_ssh_grep_is_fail_fast_on_symlink_missing_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import stat as stat_mod
    from types import SimpleNamespace

    import asyncssh

    target = SSHTarget("test", "/workspace")
    sym_sftp = SimpleNamespace(
        lstat=AsyncMock(return_value=SimpleNamespace(permissions=stat_mod.S_IFLNK | 0o777, size=0)),
    )
    monkeypatch.setattr(target, "open_sftp", AsyncMock(return_value=sym_sftp))
    with pytest.raises(SandboxViolationError):
        await grep_target_matches(target, "needle", root="escape")

    missing_sftp = SimpleNamespace(lstat=AsyncMock(side_effect=asyncssh.SFTPNoSuchFile("missing")))
    monkeypatch.setattr(target, "open_sftp", AsyncMock(return_value=missing_sftp))
    with pytest.raises(FileNotFoundError):
        await grep_target_matches(target, "needle", root="does-not-exist")

    dir_sftp = SimpleNamespace(
        lstat=AsyncMock(return_value=SimpleNamespace(permissions=stat_mod.S_IFDIR | 0o755, size=0)),
    )
    monkeypatch.setattr(target, "open_sftp", AsyncMock(return_value=dir_sftp))
    monkeypatch.setattr(target, "_ssh_exec", AsyncMock(return_value=CommandResult(-1, "", "", timed_out=True)))
    with pytest.raises(TimeoutError):
        await grep_target_matches(target, "needle")


async def test_ssh_targets_share_endpoint_capacity(monkeypatch: pytest.MonkeyPatch) -> None:
    release = asyncio.Event()
    saturated = asyncio.Event()
    launched = 0

    async def run(*args: object, **kwargs: object) -> CommandResult:
        nonlocal launched
        launched += 1
        if launched == 3:
            saturated.set()
        await release.wait()
        return CommandResult(0, "", "")

    monkeypatch.setattr(SSHTarget, "_run_remote_process", run)
    targets = [SSHTarget("test", f"/workspace/{i}") for i in range(5)]
    tasks = [asyncio.create_task(t.exec_command("true")) for t in targets[:3]]
    try:
        await asyncio.wait_for(saturated.wait(), 2)
        cancel = CancellationToken()
        queued = asyncio.create_task(targets[3].exec_command("true", cancel=cancel))
        tasks.append(asyncio.create_task(targets[4].exec_command("true")))
        await asyncio.sleep(0)
        cancel.cancel()
        with pytest.raises(RunCancelledError):
            await asyncio.wait_for(queued, 2)
        assert launched == 3
    finally:
        release.set()
        await asyncio.gather(*tasks)
    assert launched == 4


@pytest.mark.parametrize("python_fallback", [pytest.param(False, marks=pytest.mark.integration), True])
async def test_grep_prunes_noise_unless_explicitly_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, python_fallback: bool,
) -> None:
    for folder in ("src", "node_modules/pkg", "nested/.venv", ".nanotask/worktrees/wt", "ui_dist"):
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        (directory / "hit.txt").write_text("needle\n", encoding="utf-8")
    target = LocalTarget(tmp_path)
    if python_fallback:
        monkeypatch.setattr(target, "exec_command", AsyncMock(side_effect=FileNotFoundError("rg")))
    elif not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    assert [(h["path"], h["line"], h["text"]) for h in await grep_target_matches(target, "needle")] == [("src/hit.txt", 1, "needle")]
    assert [(h["path"], h["line"], h["text"]) for h in await grep_target_matches(target, "needle", root="node_modules/pkg")] == [("node_modules/pkg/hit.txt", 1, "needle")]
    assert [(h["path"], h["line"], h["text"]) for h in await grep_target_matches(target, "needle", root=".nanotask/worktrees/wt")] == [(".nanotask/worktrees/wt/hit.txt", 1, "needle")]


async def test_ssh_patch_preflight_rejects_symlink_without_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    import stat as stat_mod
    from types import SimpleNamespace

    import asyncssh

    target = SSHTarget("test", "/workspace")
    checked: list[str] = []

    class FakeSFTP:
        async def lstat(self, path: str) -> object:
            checked.append(path)
            if path == "/workspace/link":
                return SimpleNamespace(permissions=stat_mod.S_IFLNK | 0o777, size=0)
            raise asyncssh.SFTPNoSuchFile("missing")

        async def stat(self, path: str) -> object:
            raise asyncssh.SFTPNoSuchFile("missing")

    monkeypatch.setattr(target, "_sftp", AsyncMock(return_value=FakeSFTP()))
    result = await apply_patch(target, _patch(
        "*** Add File: new.txt", "+new", "*** Add File: link/other.txt", "+other",
    ), None)
    assert result.is_error and "cannot validate remote path" in result.plain_text()
    assert "/workspace/link" in checked


async def test_empty_file_add_and_delete_still_emit_diffs(tmp_path: Path) -> None:
    target = LocalTarget(tmp_path)
    (tmp_path / "old").touch()
    result = await apply_patch(target, _patch("*** Add File: new", "*** Delete File: old"), None)
    assert not result.is_error and (tmp_path / "new").read_bytes() == b""
    assert not (tmp_path / "old").exists()
    assert [a.data["diff"] for a in result.artifacts] == [
        "--- /dev/null\n+++ b/new\n", "--- a/old\n+++ /dev/null\n",
    ]


async def test_apply_patch_normalizes_in_workspace_absolute_paths_and_rejects_escapes(tmp_path: Path) -> None:
    # 1. Pure parser normalization for POSIX (SSH Mac) and Windows workspaces
    mac_ops = parse_codex_patch(
        _patch(
            "*** Update File: /Users/dev/cloud_phone/internal/runner.go",
            "*** Move to: /Users/dev/cloud_phone/internal/runner_v2.go",
            "@@",
            "-old",
            "+new",
        ),
        workspace_root="/Users/dev/cloud_phone",
    )
    assert (mac_ops[0].path, mac_ops[0].destination) == ("internal/runner.go", "internal/runner_v2.go")

    win_ops = parse_codex_patch(
        _patch("*** Add File: C:\\Users\\dev\\repo\\src\\a.py", "+x = 1"),
        workspace_root="C:\\Users\\dev\\repo",
    )
    assert win_ops[0].path == "src/a.py"

    # Prefix attack, outside workspace, traversal, and .git MUST still fail
    for bad in (
        "/Users/dev/cloud_phone_evil/a.go",
        "/etc/passwd",
        "/Users/dev/cloud_phone/../secret.txt",
        "/Users/dev/cloud_phone/.git/HEAD",
    ):
        with pytest.raises(PatchApplyError):
            parse_codex_patch(_patch(f"*** Add File: {bad}", "+no"), workspace_root="/Users/dev/cloud_phone")

    # 2. End-to-end LocalTarget apply_patch accepts absolute path inside workspace
    (tmp_path / "sub").mkdir()
    target_file = tmp_path / "sub" / "hello.txt"
    target_file.write_text("before\n", encoding="utf-8")
    target = LocalTarget(tmp_path)
    res = await apply_patch(
        target,
        _patch(f"*** Update File: {target_file}", "@@", "-before", "+after"),
        None,
    )
    assert not res.is_error
    assert target_file.read_text(encoding="utf-8") == "after\n"


@pytest.mark.asyncio
async def test_apply_patch_unified_hunk_header_and_edit_crlf(tmp_path: Path) -> None:
    from nanotask.app import HarnessBuilder
    from nanotask.core import CancellationToken, RunState, ToolContext
    from nanotask.core.replay import ReplayProvider
    from nanotask.core.types import ProviderResponse
    from nanotask.packs import FsPack

    crlf_file = tmp_path / "pyproject.toml"
    crlf_file.write_bytes(b'deps = [\r\n    "a>=1.0",\r\n    "b>=2.0",\r\n]\r\n')
    target = LocalTarget(tmp_path)

    patch_res = await apply_patch(
        target,
        _patch(
            "*** Update File: pyproject.toml",
            "@@ -1,4 +1,5 @@",
            " deps = [",
            '     "a>=1.0",',
            '     "b>=2.0",',
            '+    "c>=3.0",',
            " ]",
        ),
        None,
    )
    assert not patch_res.is_error, patch_res.plain_text()
    assert crlf_file.read_bytes() == b'deps = [\r\n    "a>=1.0",\r\n    "b>=2.0",\r\n    "c>=3.0",\r\n]\r\n'

    harness = (
        HarnessBuilder(target=target)
        .with_provider(ReplayProvider([ProviderResponse(text="ok")]))
        .with_pack(FsPack(target))
        .build()
    )
    edit_tool = harness.engine.tools.get("edit")
    assert edit_tool is not None
    state = RunState()
    ctx = ToolContext(run_id=state.run_id, turn=1, call_id="ed1", cancel=CancellationToken(), state=state)
    out = await edit_tool.execute(
        {
            "path": "pyproject.toml",
            "old_string": 'deps = [\n    "a>=1.0",\n    "b>=2.0",\n',
            "new_string": 'deps = [\n    "a>=1.0",\n    "b>=2.1",\n',
        },
        ctx,
    )
    assert not out.is_error, out.plain_text()
    assert crlf_file.read_bytes() == b'deps = [\r\n    "a>=1.0",\r\n    "b>=2.1",\r\n    "c>=3.0",\r\n]\r\n'
