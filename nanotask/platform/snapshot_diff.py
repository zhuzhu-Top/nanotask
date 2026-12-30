"""Forward diff and per-file selective restore helpers for SnapshotManager."""

from __future__ import annotations

import difflib
import json
import os
import shlex
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path, PurePosixPath
from typing import Any

from nanotask.core import ExecutionTarget
from nanotask.platform.target import LocalTarget

_IGNORED_DIFF_DIRS = frozenset({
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


def _is_ignored(rel: str) -> bool:
    return any(part in _IGNORED_DIFF_DIRS for part in rel.replace("\\", "/").split("/"))


async def git_diff_between(
    target: ExecutionTarget,
    base_ref: str,
    head_ref: str,
    *,
    infer_language: Callable[[str], str],
) -> list[dict[str, Any]]:
    ns_res = await target.exec_command(
        ["git", "diff", "--name-status", base_ref, head_ref], timeout=15.0
    )
    if ns_res.exit_code != 0:
        raise RuntimeError(ns_res.stderr or "git diff --name-status failed")

    entries: list[tuple[str, str]] = []
    for line in ns_res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        code = parts[0].strip()
        rel = parts[-1].strip().replace("\\", "/")
        if not rel or _is_ignored(rel):
            continue
        status = "A" if code.startswith("A") else "D" if code.startswith("D") else "M"
        entries.append((rel, status))

    results: list[dict[str, Any]] = []
    for rel, status in entries[:100]:
        d_res = await target.exec_command(
            ["git", "diff", "--unified=3", base_ref, head_ref, "--", rel], timeout=15.0
        )
        diff_text = d_res.stdout
        added = sum(
            1 for ln in diff_text.splitlines() if ln.startswith("+") and not ln.startswith("+++")
        )
        removed = sum(
            1 for ln in diff_text.splitlines() if ln.startswith("-") and not ln.startswith("---")
        )
        results.append({
            "path": rel,
            "status": status,
            "language": infer_language(rel),
            "added": added,
            "removed": removed,
            "diff": diff_text,
        })
    return results


async def git_restore_paths(
    target: ExecutionTarget,
    target_ref: str,
    paths: list[str],
    preview_fn: Callable[[ExecutionTarget, str], Awaitable[list[Any]]],
) -> tuple[int, int, int]:
    wanted = {p.replace("\\", "/").strip() for p in paths if p.strip()}
    if not wanted:
        return 0, 0, 0
    impacts = [i for i in await preview_fn(target, target_ref) if i.path in wanted]
    to_delete = [i.path for i in impacts if i.action == "delete"]
    to_checkout = [i.path for i in impacts if i.action in {"modify", "restore"}]

    for rel in to_delete:
        st = await target.stat(rel)
        if st.exists and st.is_file:
            await target.delete_path(rel)

    if to_checkout:
        if isinstance(target, LocalTarget):
            fd, idx_path = tempfile.mkstemp(prefix="nt_rst_", suffix=".idx")
            os.close(fd)
            Path(idx_path).unlink(missing_ok=True)
            try:
                env = {"GIT_INDEX_FILE": idx_path}
                rt = await target.exec_command(["git", "read-tree", target_ref], env=env, timeout=15.0)
                if rt.exit_code != 0:
                    raise RuntimeError(f"git read-tree failed: {rt.stderr}")
                co = await target.exec_command(
                    ["git", "checkout-index", "-f", "--", *to_checkout], env=env, timeout=20.0
                )
                if co.exit_code != 0:
                    raise RuntimeError(f"git checkout-index failed: {co.stderr}")
            finally:
                Path(idx_path).unlink(missing_ok=True)
        else:
            quoted_paths = " ".join(shlex.quote(p) for p in to_checkout)
            cmd = (
                'TMP_IDX=$(mktemp /tmp/nt_rst_XXXXXX) && rm -f "$TMP_IDX" && '
                'trap \'rm -f "$TMP_IDX"\' EXIT && '
                f'GIT_INDEX_FILE="$TMP_IDX" git read-tree {shlex.quote(target_ref)} && '
                f'GIT_INDEX_FILE="$TMP_IDX" git checkout-index -f -- {quoted_paths}'
            )
            res = await target.exec_command(cmd, timeout=25.0)
            if res.exit_code != 0:
                raise RuntimeError(f"remote git restore failed: {res.stderr}")

    mod = sum(1 for i in impacts if i.action == "modify")
    rest = sum(1 for i in impacts if i.action == "restore")
    return mod, rest, len(to_delete)


async def cas_diff_between(
    target: ExecutionTarget,
    base_manifest: Path,
    head_manifest: Path | None,
    blobs_dir: Path,
    scan_fn: Callable[[ExecutionTarget], Awaitable[tuple[dict[str, dict[str, Any]], set[str]]]],
    infer_language: Callable[[str], str],
) -> list[dict[str, Any]]:
    base_data = json.loads(base_manifest.read_text(encoding="utf-8"))
    base_files: dict[str, dict[str, Any]] = dict(base_data.get("files", {}))
    if head_manifest is not None:
        head_data = json.loads(head_manifest.read_text(encoding="utf-8"))
        head_files: dict[str, dict[str, Any]] = dict(head_data.get("files", {}))
    else:
        head_files, _ = await scan_fn(target)

    results: list[dict[str, Any]] = []
    for rel in sorted(set(base_files) | set(head_files)):
        if _is_ignored(rel):
            continue
        in_base = rel in base_files
        in_head = rel in head_files
        if in_base and in_head and base_files[rel]["sha256"] == head_files[rel]["sha256"]:
            continue

        base_text = ""
        if in_base:
            blob = blobs_dir / str(base_files[rel]["sha256"])
            if blob.exists():
                raw = blob.read_bytes()
                if b"\x00" not in raw[:2048]:
                    base_text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")

        head_text = ""
        if in_head:
            if head_manifest is not None:
                blob = blobs_dir / str(head_files[rel]["sha256"])
                raw = blob.read_bytes() if blob.exists() else b""
            else:
                raw = await target.read_bytes(rel, max_bytes=256_000)
            if b"\x00" not in raw[:2048]:
                head_text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")

        diff_lines = list(
            difflib.unified_diff(
                base_text.splitlines(),
                head_text.splitlines(),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
                lineterm="",
                n=3,
            )
        )
        diff_text = "\n".join(diff_lines)
        added = sum(1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++"))
        removed = sum(1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---"))
        status = "A" if not in_base else "D" if not in_head else "M"
        results.append({
            "path": rel,
            "status": status,
            "language": infer_language(PurePosixPath(rel).name),
            "added": added,
            "removed": removed,
            "diff": diff_text,
        })
        if len(results) >= 100:
            break
    return results
