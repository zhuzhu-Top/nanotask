"""Language-aware lint & type diagnostics runner (ruff, mypy, tsc) for self-iteration."""

from __future__ import annotations

import asyncio
import importlib.util
import shutil
import sys
from collections.abc import Awaitable, Sequence
from pathlib import Path
from typing import Any

from nanotask.core import ExecutionTarget
from nanotask.platform import resolve_app_paths
from nanotask.platform.target import LocalTarget


def _find_tool(name: str) -> list[str] | None:
    """Resolve a Python CLI tool via current interpreter first, falling back to PATH."""
    if name in {"ruff", "mypy"}:
        if importlib.util.find_spec(name) is not None:
            return [sys.executable, "-m", name]
        found = shutil.which(name)
        return [found] if found else None
    found = shutil.which(name)
    return [found] if found else None


async def _run_check(
    target: ExecutionTarget,
    tool_name: str,
    command: str | Sequence[str],
    *,
    cwd: str = ".",
    timeout: float = 30.0,
) -> dict[str, Any]:
    res = await target.exec_command(command, cwd=cwd, timeout=timeout)
    return {
        "tool": tool_name,
        "ok": res.exit_code == 0,
        "exit_code": res.exit_code,
        "output": (res.stdout + ("\n" + res.stderr if res.stderr else "")).strip()[:4000],
    }


async def run_diagnostics(
    target: ExecutionTarget,
    paths: Sequence[str] = (),
) -> dict[str, Any]:
    """Run fast parallel static diagnostics (ruff/mypy for Python, tsc for TypeScript) on target paths."""
    py_paths: list[str] = []
    ts_paths: list[str] = []
    for raw in paths:
        clean = raw.strip()
        if not clean:
            continue
        if isinstance(target, LocalTarget):
            clean = str(target.sandbox.resolve(clean))
        suffix = Path(clean).suffix.casefold()
        if suffix in {".py", ".pyi"}:
            py_paths.append(clean)
        elif suffix in {".ts", ".tsx", ".js", ".jsx"}:
            ts_paths.append(clean)

    tasks: list[Awaitable[dict[str, Any]]] = []
    if py_paths or not paths:
        targets = py_paths or ["."]
        ruff_cmd = _find_tool("ruff")
        if ruff_cmd is not None:
            tasks.append(_run_check(target, "ruff", [*ruff_cmd, "check", *targets], timeout=30.0))
        if py_paths:
            mypy_cmd = _find_tool("mypy")
            if mypy_cmd is not None:
                cache_args: list[str] = []
                if isinstance(target, LocalTarget):
                    cache_dir = resolve_app_paths().cache_dir / "diagnostics-mypy"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    cache_args = ["--cache-dir", str(cache_dir)]
                tasks.append(
                    _run_check(
                        target,
                        "mypy",
                        [*mypy_cmd, "--follow-imports=silent", *cache_args, *py_paths],
                        timeout=60.0,
                    )
                )

    if ts_paths:
        ui_dir = Path(target.workspace) / "ui"
        tsc_cwd = "ui" if (ui_dir / "tsconfig.json").is_file() else "."
        tasks.append(_run_check(target, "tsc", "npx tsc --noEmit", cwd=tsc_cwd, timeout=60.0))

    checks = list(await asyncio.gather(*tasks)) if tasks else []
    all_ok = all(bool(c["ok"]) for c in checks) if checks else True
    return {"ok": all_ok, "paths": list(paths), "checks": checks}
