"""Attachment resolution helpers for ControlPlaneHub."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from nanotask.core import ContentPart, ExecutionTarget, ImagePart, TextPart, new_id
from nanotask.platform import LocalTarget, SandboxViolationError


async def read_line_range(target: ExecutionTarget, path: str, start_line: int, end_line: int) -> str:
    try:
        raw = await target.read_bytes(path, max_bytes=256_000)
        lines = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").splitlines()
        s = max(0, start_line - 1)
        e = max(s + 1, end_line)
        return "\n".join(lines[s:e])
    except Exception:
        return ""


async def resolve_attachments(
    target: ExecutionTarget | None,
    raw_items: list[Any],
    *,
    resolve_upload: Callable[[str], Path | None],
) -> tuple[list[ContentPart], list[dict[str, Any]]]:
    """Auto-inject attached files/ranges/images/changes into ContentParts + compact UI chips."""
    parts: list[ContentPart] = []
    chips: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        part, chip = await _resolve_one(target, item, resolve_upload=resolve_upload)
        if part is not None:
            parts.append(part)
        if chip is not None:
            chips.append(chip)
    return parts, chips


async def _resolve_one(
    target: ExecutionTarget | None,
    item: dict[str, Any],
    *,
    resolve_upload: Callable[[str], Path | None],
) -> tuple[ContentPart | None, dict[str, Any] | None]:
    kind = str(item.get("kind", "file"))
    att_id = str(item.get("id") or new_id("att"))
    path = str(item.get("path", "")).strip()
    label = str(item.get("label") or path or kind)

    if kind == "image":
        upload_id = str(item.get("upload_id", "")).strip()
        resolved: Path | None = None
        if upload_id:
            resolved = resolve_upload(upload_id)
        elif path and isinstance(target, LocalTarget):
            try:
                resolved = target.sandbox.resolve(path, write=False, must_exist=True)
            except (SandboxViolationError, OSError):
                return None, None
        if resolved is None or not resolved.is_file():
            return None, None
        mime = str(item.get("mime_type") or "image/png")
        url = str(item.get("url") or (f"/api/workspace/uploads/{upload_id}" if upload_id else ""))
        return (
            ImagePart(path=resolved.as_posix(), mime_type=mime, summary=label),
            {"id": att_id, "kind": "image", "label": label, "path": resolved.as_posix(), "url": url, "mime_type": mime},
        )

    if kind == "range":
        start_l = int(item.get("start_line") or 1)
        end_l = int(item.get("end_line") or start_l)
        content = str(item.get("content", ""))
        if not content and target is not None and path:
            content = await read_line_range(target, path, start_l, end_l)
        clipped = content[:16_000]
        block = f"[Attached snippet: {path}:L{start_l}-L{end_l}]\n```\n{clipped}\n```"
        return (
            TextPart(block),
            {
                "id": att_id,
                "kind": "range",
                "label": f"{Path(path).name}:L{start_l}-L{end_l}" if path else label,
                "path": path,
                "start_line": start_l,
                "end_line": end_l,
                "preview": clipped[:240],
                "line_count": len(clipped.splitlines()),
            },
        )

    if kind == "pasted":
        content = str(item.get("content", ""))
        lines = len(content.splitlines())
        clipped = content[:24_000]
        return (
            TextPart(f"[Attached pasted text ({lines} lines)]\n```\n{clipped}\n```"),
            {"id": att_id, "kind": "pasted", "label": label or f"Pasted ({lines} lines)", "preview": clipped[:240], "line_count": lines},
        )

    if kind == "changes" and target is not None:
        res = await target.exec_command(["git", "diff", "HEAD", "--unified=3"], timeout=15.0)
        diff_text = (res.stdout or "(no uncommitted changes)")[:20_000]
        return (
            TextPart(f"[Attached current Git diff]\n```diff\n{diff_text}\n```"),
            {"id": att_id, "kind": "changes", "label": "@GitChanges", "preview": diff_text[:200]},
        )

    if kind == "folder" and target is not None and path:
        entries = await target.list_dir(path)
        listing = "\n".join(f"{'d' if e.is_dir else 'f'} {e.path}" for e in entries[:100])
        return (
            TextPart(f"[Attached folder listing: {path}]\n```\n{listing}\n```"),
            {"id": att_id, "kind": "folder", "label": Path(path).name + "/", "path": path, "preview": listing[:200]},
        )

    if kind == "file":
        content = str(item.get("content", ""))
        if not content and target is not None and path:
            try:
                raw = await target.read_bytes(path, max_bytes=16_384)
                if b"\x00" not in raw[:2048]:
                    content = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
            except Exception:
                content = ""
        note = f"\n... (truncated; read full file at {path})" if len(content) >= 16_000 else ""
        block = f"[Attached file: {path}]\n```\n{content[:16_000]}{note}\n```" if content else f"[Referenced file: {path}]"
        return (
            TextPart(block),
            {"id": att_id, "kind": "file", "label": Path(path).name if path else label, "path": path, "preview": content[:200], "line_count": len(content.splitlines())},
        )

    return None, None
