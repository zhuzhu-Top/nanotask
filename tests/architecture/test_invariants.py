"""Architectural invariants enforced on every commit and CI run.

See docs/REFACTOR-PLAN-V2.md Section 2 (Anti-Rot Invariants).
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from nanotask.core.events import EventKind

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOT = REPO_ROOT / "nanotask"
CORE_DIR = ROOT / "core"

NON_PROJECTED_EVENT_KINDS = frozenset({
    EventKind.HOOK_DECISION,
    EventKind.VERIFIER_CHECKED,
    EventKind.CHECKPOINT_SAVED,
})

MAX_CORE_FILES = 12
MAX_CORE_CODE_LINES = 1800
MAX_MODULE_CODE_LINES = 650

ALLOWED_LAYER_IMPORTS: dict[str, set[str]] = {
    "core": {"core"},
    "platform": {"core", "platform"},
    "providers": {"core", "platform", "providers"},
    "acp": {"core", "platform", "acp"},
    "gateway": {"core", "platform", "providers", "gateway"},
    "storage": {"core", "platform", "storage"},
    "packs": {"core", "platform", "packs"},
    "app": {"core", "platform", "providers", "acp", "storage", "packs", "app"},
    "server": {"core", "platform", "providers", "acp", "gateway", "storage", "packs", "app", "server"},
    "cli": {"core", "platform", "providers", "acp", "gateway", "storage", "packs", "app", "server", "cli"},
}

FORBIDDEN_PLATFORM_MODULES = frozenset({"msvcrt", "fcntl", "winreg", "termios", "pty"})
FORBIDDEN_PLATFORM_ATTRS = frozenset({
    ("os", "name"),
    ("sys", "platform"),
    ("ctypes", "windll"),
})

NON_CONCRETE_BASE_NAMES = frozenset({
    "Protocol",
    "Generic",
    "Enum",
    "StrEnum",
    "IntEnum",
    "ABC",
    "Exception",
    "RuntimeError",
    "ValueError",
    "BaseModel",
})


@dataclass(frozen=True, slots=True)
class _ModuleInfo:
    code_lines: int
    classes: tuple[tuple[str, tuple[str, ...]], ...]
    imports: tuple[tuple[str, tuple[str, ...]], ...]
    private_imports: tuple[tuple[str, str], ...]
    platform_attrs: tuple[tuple[str, str], ...]
    init_forbidden: tuple[str, ...]


@lru_cache(maxsize=4)
def _python_files(directory: Path = ROOT) -> tuple[Path, ...]:
    if not directory.exists():
        return ()
    return tuple(sorted(p for p in directory.rglob("*.py") if "__pycache__" not in p.parts))


def _base_name(base: ast.expr) -> str:
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    if isinstance(base, ast.Subscript):
        if isinstance(base.value, ast.Name):
            return base.value.id
        if isinstance(base.value, ast.Attribute):
            return base.value.attr
    return ""


def _child_stmts(node: ast.stmt) -> list[ast.stmt]:
    out: list[ast.stmt] = []
    for attr in ("body", "orelse", "finalbody"):
        child = getattr(node, attr, None)
        if isinstance(child, list):
            out.extend(child)
    for attr in ("handlers", "cases"):
        group = getattr(node, attr, None)
        if isinstance(group, list):
            for entry in group:
                out.extend(entry.body)
    return out


def _collect_platform_attrs(tree: ast.AST, source: str) -> tuple[tuple[str, str], ...]:
    if not ("os.name" in source or "sys.platform" in source or "windll" in source):
        return ()
    attrs: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            pair = (node.value.id, node.attr)
            if pair in FORBIDDEN_PLATFORM_ATTRS:
                attrs.append(pair)
    return tuple(attrs)


def _collect_init_forbidden(path: Path, tree: ast.Module) -> tuple[str, ...]:
    if path.name != "__init__.py":
        return ()
    for node in tree.body:
        is_doc = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        allowed = isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.AnnAssign))
        if not (allowed or is_doc):
            return (type(node).__name__,)
    return ()


@lru_cache(maxsize=256)
def _inspect_module(path: Path) -> _ModuleInfo:
    source = path.read_text(encoding="utf-8")
    code_lines = sum(
        1 for line in source.splitlines()
        if (stripped := line.strip()) and not stripped.startswith("#")
    )
    tree = ast.parse(source)
    classes: list[tuple[str, tuple[str, ...]]] = []
    imports: list[tuple[str, tuple[str, ...]]] = []
    private_imports: list[tuple[str, str]] = []
    stack: list[ast.stmt] = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, ast.ClassDef):
            concrete = tuple(
                name for base in node.bases
                if (name := _base_name(base)) and name not in NON_CONCRETE_BASE_NAMES
            )
            classes.append((node.name, concrete))
            stack.extend(node.body)
        elif isinstance(node, ast.Import):
            imports.extend((alias.name, ()) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = tuple(a.name for a in node.names)
            imports.append((node.module, names))
            if node.module.startswith("nanotask"):
                private_imports.extend(
                    (node.module, n) for n in names if n.startswith("_") and not n.startswith("__")
                )
        else:
            stack.extend(_child_stmts(node))

    return _ModuleInfo(
        code_lines=code_lines,
        classes=tuple(classes),
        imports=tuple(imports),
        private_imports=tuple(private_imports),
        platform_attrs=_collect_platform_attrs(tree, source),
        init_forbidden=_collect_init_forbidden(path, tree),
    )


def _layer_of(path: Path) -> str | None:
    rel = path.relative_to(ROOT)
    return rel.parts[0] if len(rel.parts) > 1 else None


def _pack_name_of(path: Path) -> str | None:
    rel = path.relative_to(ROOT)
    if len(rel.parts) >= 3 and rel.parts[0] == "packs":
        return rel.parts[1]
    return None


def test_rule_1_zero_mixins() -> None:
    """Forbid Mixin classes and multi-concrete-base inheritance."""
    offenders: list[str] = []
    for path in _python_files():
        for name, concrete_bases in _inspect_module(path).classes:
            if "mixin" in name.casefold():
                offenders.append(f"{path.relative_to(ROOT)}: forbidden Mixin class {name}")
            if len(concrete_bases) > 1:
                offenders.append(
                    f"{path.relative_to(ROOT)}: class {name} inherits multiple concrete bases {list(concrete_bases)}"
                )
    assert not offenders, "\n".join(offenders)


def test_rule_2_microkernel_budget_and_stdlib_only() -> None:
    """Keep nanotask/core/ minimal (<= 12 files, <= 1800 code lines) and stdlib-only."""
    core_files = _python_files(CORE_DIR)
    assert len(core_files) <= MAX_CORE_FILES, (
        f"nanotask/core/ has {len(core_files)} files (limit {MAX_CORE_FILES})"
    )
    total_lines = sum(_inspect_module(p).code_lines for p in core_files)
    assert total_lines <= MAX_CORE_CODE_LINES, (
        f"nanotask/core/ has {total_lines} code lines (limit {MAX_CORE_CODE_LINES})"
    )

    stdlib = sys.stdlib_module_names
    forbidden: list[str] = []
    for path in core_files:
        for mod, _ in _inspect_module(path).imports:
            top = mod.split(".")[0]
            if top == "nanotask":
                parts = mod.split(".")
                if len(parts) < 2 or parts[1] != "core":
                    forbidden.append(f"{path.relative_to(ROOT)} imports non-core {mod}")
            elif top not in stdlib and top != "__future__":
                forbidden.append(f"{path.relative_to(ROOT)} imports third-party {mod}")
    assert not forbidden, "\n".join(forbidden)


def test_rule_3_single_platform_boundary() -> None:
    """OS/platform branching is only allowed inside nanotask/platform/."""
    offenders: list[str] = []
    for path in _python_files():
        if _layer_of(path) == "platform":
            continue
        info = _inspect_module(path)
        for mod, _ in info.imports:
            if mod.split(".")[0] in FORBIDDEN_PLATFORM_MODULES:
                offenders.append(f"{path.relative_to(ROOT)} imports OS-specific module {mod}")
        for obj, attr in info.platform_attrs:
            offenders.append(f"{path.relative_to(ROOT)} accesses {obj}.{attr} outside platform/")
    assert not offenders, "\n".join(offenders)


def test_rule_4_strict_dag_and_zero_cross_pack_imports() -> None:
    """Enforce top-down DAG dependencies and forbid packs from importing each other."""
    offenders: list[str] = []
    for path in _python_files():
        src_layer = _layer_of(path)
        if src_layer is None:
            continue
        allowed = ALLOWED_LAYER_IMPORTS.get(src_layer, set())
        src_pack = _pack_name_of(path)
        for mod, names in _inspect_module(path).imports:
            if not mod.startswith("nanotask."):
                continue
            parts = mod.split(".")
            dst_layer = parts[1]
            if dst_layer not in allowed:
                offenders.append(
                    f"{path.relative_to(ROOT)} ({src_layer}) -> forbidden import {mod} ({dst_layer})"
                )
            if src_pack is not None and dst_layer == "packs":
                dst_pack = parts[2] if len(parts) >= 3 else None
                if dst_pack is not None and dst_pack != src_pack:
                    offenders.append(
                        f"{path.relative_to(ROOT)} (pack {src_pack}) -> forbidden cross-pack import {mod}"
                    )
                if dst_pack is None:
                    for imported_name in names:
                        if imported_name != src_pack:
                            offenders.append(
                                f"{path.relative_to(ROOT)} (pack {src_pack}) -> forbidden import nanotask.packs.{imported_name}"
                            )
    assert not offenders, "\n".join(offenders)


def test_rule_5_init_files_declarative_only() -> None:
    """__init__.py files must only contain docstrings, imports, and assignments."""
    offenders: list[str] = []
    for path in _python_files():
        if path.name != "__init__.py":
            continue
        for kind in _inspect_module(path).init_forbidden:
            offenders.append(f"{path.relative_to(ROOT)} contains {kind}")
    assert not offenders, "\n".join(offenders)


def test_rule_6_no_private_cross_module_imports() -> None:
    """Never import private (_name) symbols across nanotask modules."""
    offenders: list[str] = []
    for path in _python_files():
        for mod, name in _inspect_module(path).private_imports:
            offenders.append(f"{path.relative_to(ROOT)} imports private {mod}.{name}")
    assert not offenders, "\n".join(offenders)


def test_rule_7_projection_event_parity() -> None:
    """Every EventKind must be handled identically by Python and TS projections or explicitly excluded."""
    py_path = ROOT / "server" / "projection.py"
    ts_path = REPO_ROOT / "ui" / "src" / "store" / "runProjection.ts"
    py_tree = ast.parse(py_path.read_text(encoding="utf-8"))

    py_handled: set[EventKind] = set()
    for node in ast.walk(py_tree):
        if (
            isinstance(node, ast.FunctionDef)
            and node.name in {"_reduce_run_event", "_apply_control_events"}
        ):
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Attribute)
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == "EventKind"
                    and hasattr(EventKind, sub.attr)
                ):
                    py_handled.add(getattr(EventKind, sub.attr))

    ts_src = ts_path.read_text(encoding="utf-8")
    ts_cases = set(re.findall(r'case\s+"([a-z]+\.[a-z_]+)"\s*:', ts_src))
    ts_handled = {EventKind(k) for k in ts_cases}

    assert py_handled == ts_handled, (
        f"Python/TS projection drift: only_py={sorted(k.value for k in py_handled - ts_handled)}, "
        f"only_ts={sorted(k.value for k in ts_handled - py_handled)}"
    )
    assert py_handled.isdisjoint(NON_PROJECTED_EVENT_KINDS), (
        f"Event handled in projection is also listed in NON_PROJECTED_EVENT_KINDS: "
        f"{sorted(k.value for k in py_handled & NON_PROJECTED_EVENT_KINDS)}"
    )
    missing = set(EventKind) - py_handled - NON_PROJECTED_EVENT_KINDS
    assert not missing, (
        f"Unaccounted EventKind(s) missing from both projections and NON_PROJECTED_EVENT_KINDS: "
        f"{sorted(k.value for k in missing)}"
    )


def test_rule_8_no_raw_provider_reads_in_projection() -> None:
    """Mode-agnostic projection must read active backend via SettingsView.active_model(), never .settings.provider."""
    py_path = ROOT / "server" / "projection.py"
    source = py_path.read_text(encoding="utf-8")
    assert ".settings.provider" not in source, (
        "nanotask/server/projection.py must use SettingsView.active_model()/active_healthy() "
        "instead of hardcoding .settings.provider"
    )


def test_rule_9_module_size_budget() -> None:
    """Keep every Python module concise and maintainable (<= 650 code lines)."""
    offenders: list[str] = []
    for path in _python_files():
        lines = _inspect_module(path).code_lines
        if lines > MAX_MODULE_CODE_LINES:
            offenders.append(f"{path.relative_to(ROOT)}: {lines} code lines (limit {MAX_MODULE_CODE_LINES})")
    assert not offenders, "\n".join(offenders)

