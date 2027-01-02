"""Persistent local SQLite + FTS5 Shared Memory Graph (zero vector/external deps)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import sqlite3
import threading
from collections import deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

from nanotask.core.types import new_id, utc_now_iso

NodeKind = Literal["goal", "attempt", "obstacle", "finding", "pitfall"]
NodeStatus = Literal[
    "active",
    "succeeded",
    "failed",
    "deviated",
    "verified",
    "refuted",
    "human_verified",
    "superseded",
]
NodeConfidence = Literal["inferred", "verified", "human_verified"]
EdgeKind = Literal[
    "spawns",
    "blocked_by",
    "pivots_to",
    "confirms",
    "refutes",
    "yields_pitfall",
    "relates_to",
]

VALID_NODE_KINDS = frozenset({"goal", "attempt", "obstacle", "finding", "pitfall"})
VALID_NODE_STATUSES = frozenset({
    "active", "succeeded", "failed", "deviated", "verified", "refuted", "human_verified", "superseded",
})
VALID_CONFIDENCES = frozenset({"inferred", "verified", "human_verified"})
VALID_EDGE_KINDS = frozenset({
    "spawns", "blocked_by", "pivots_to", "confirms", "refutes", "yields_pitfall", "relates_to",
})

_GRAPH_SCHEMA = """
CREATE TABLE IF NOT EXISTS mg_nodes (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    thread_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    keywords_json TEXT NOT NULL DEFAULT '[]',
    files_json TEXT NOT NULL DEFAULT '[]',
    turns_json TEXT NOT NULL DEFAULT '[]',
    confidence TEXT NOT NULL DEFAULT 'inferred',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mg_edges (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    src_id TEXT NOT NULL REFERENCES mg_nodes(id) ON DELETE CASCADE,
    dst_id TEXT NOT NULL REFERENCES mg_nodes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(src_id, dst_id, kind)
);

CREATE VIRTUAL TABLE IF NOT EXISTS mg_nodes_fts USING fts5(
    node_id UNINDEXED,
    scope UNINDEXED,
    title,
    detail,
    keywords,
    files,
    tokenize = 'unicode61'
);

CREATE INDEX IF NOT EXISTS idx_mg_nodes_scope ON mg_nodes(scope, updated_at);
CREATE INDEX IF NOT EXISTS idx_mg_nodes_run ON mg_nodes(run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_mg_edges_src ON mg_edges(src_id);
CREATE INDEX IF NOT EXISTS idx_mg_edges_dst ON mg_edges(dst_id);
"""

_TOKEN_RE = re.compile(r"[A-Za-z0-9_./:-]{2,}|[\u4e00-\u9fff]{1,}")


@dataclass(frozen=True, slots=True)
class MemoryNode:
    id: str
    scope: str
    run_id: str
    thread_id: str
    kind: NodeKind
    status: NodeStatus
    title: str
    detail: str
    keywords: tuple[str, ...]
    files: tuple[str, ...]
    source_turns: tuple[int, ...]
    confidence: NodeConfidence
    created_at: str
    updated_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope": self.scope,
            "run_id": self.run_id,
            "thread_id": self.thread_id,
            "kind": self.kind,
            "status": self.status,
            "title": self.title,
            "detail": self.detail,
            "keywords": list(self.keywords),
            "files": list(self.files),
            "source_turns": list(self.source_turns),
            "confidence": self.confidence,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True, slots=True)
class MemoryEdge:
    id: str
    scope: str
    src_id: str
    dst_id: str
    kind: EdgeKind
    note: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "scope": self.scope,
            "src_id": self.src_id,
            "dst_id": self.dst_id,
            "kind": self.kind,
            "note": self.note,
            "created_at": self.created_at,
        }


def normalize_graph_scope(host_id: str, workspace: str) -> str:
    clean_host = (host_id or "local").strip()
    clean_ws = (workspace or ".").strip().replace("\\", "/").rstrip("/") or "/"
    if clean_host == "local" and len(clean_ws) >= 2 and clean_ws[1] == ":":
        clean_ws = clean_ws[0].upper() + clean_ws[1:]
    return f"{clean_host}:{clean_ws}"


def _clean_str_tuple(raw: Any, *, max_items: int = 16, max_len: int = 200) -> tuple[str, ...]:
    if isinstance(raw, str):
        items = [s.strip() for s in re.split(r"[,;\n]+", raw) if s.strip()]
    elif isinstance(raw, Sequence):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        return ()
    deduped: list[str] = []
    seen: set[str] = set()
    for item in items:
        clipped = item[:max_len]
        key = clipped.casefold()
        if key not in seen:
            seen.add(key)
            deduped.append(clipped)
        if len(deduped) >= max_items:
            break
    return tuple(deduped)


def _clean_turns(raw: Any) -> tuple[int, ...]:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return (raw,) if raw >= 0 else ()
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    nums: set[int] = set()
    for item in raw:
        with contextlib.suppress(TypeError, ValueError):
            val = int(item)
            if val >= 0:
                nums.add(val)
    return tuple(sorted(nums)[:40])


def _row_to_node(row: sqlite3.Row) -> MemoryNode:
    kind = str(row["kind"])
    status = str(row["status"])
    conf = str(row["confidence"])
    return MemoryNode(
        id=str(row["id"]),
        scope=str(row["scope"]),
        run_id=str(row["run_id"]),
        thread_id=str(row["thread_id"]),
        kind=cast(NodeKind, kind if kind in VALID_NODE_KINDS else "finding"),
        status=cast(NodeStatus, status if status in VALID_NODE_STATUSES else "active"),
        title=str(row["title"]),
        detail=str(row["detail"]),
        keywords=tuple(json.loads(row["keywords_json"] or "[]")),
        files=tuple(json.loads(row["files_json"] or "[]")),
        source_turns=tuple(int(x) for x in json.loads(row["turns_json"] or "[]")),
        confidence=cast(NodeConfidence, conf if conf in VALID_CONFIDENCES else "inferred"),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_edge(row: sqlite3.Row) -> MemoryEdge:
    kind = str(row["kind"])
    return MemoryEdge(
        id=str(row["id"]),
        scope=str(row["scope"]),
        src_id=str(row["src_id"]),
        dst_id=str(row["dst_id"]),
        kind=cast(EdgeKind, kind if kind in VALID_EDGE_KINDS else "relates_to"),
        note=str(row["note"]),
        created_at=str(row["created_at"]),
    )


def _fts_query(query: str) -> str:
    tokens = [t.replace('"', "") for t in _TOKEN_RE.findall(query)]
    ascii_tokens = [t for t in tokens if len(t) >= 2 and all(ord(c) < 128 for c in t)]
    if not ascii_tokens:
        return ""
    return " OR ".join(f'"{t}"*' for t in ascii_tokens[:10])


def _score_node(node: MemoryNode, query: str, fts_rank: float | None) -> float:
    q = query.strip().casefold()
    text_score = 0.0
    if fts_rank is not None:
        text_score += max(0.5, 10.0 - abs(fts_rank))
    hay_title = node.title.casefold()
    hay_detail = node.detail.casefold()
    hay_kw = " ".join(node.keywords).casefold()
    hay_files = " ".join(node.files).casefold()
    if q and q in hay_title:
        text_score += 12.0
    if q and (q in hay_kw or q in hay_files):
        text_score += 10.0
    if q and q in hay_detail:
        text_score += 6.0
    for tok in _TOKEN_RE.findall(q):
        if len(tok) < 2:
            continue
        if tok in hay_title:
            text_score += 4.0
        elif tok in hay_kw or tok in hay_files:
            text_score += 3.5
        elif tok in hay_detail:
            text_score += 2.0
    if text_score <= 0.0:
        return 0.0
    bonus = 0.0
    if node.confidence == "human_verified":
        bonus += 4.0
    elif node.confidence == "verified":
        bonus += 1.5
    if node.kind == "pitfall":
        bonus += 2.5
    return text_score + bonus


class MemoryGraphStore:
    """Thread-safe SQLite + FTS5 causal memory graph shared by Observer (write), Human UI, and Working Agent (read)."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            self._conn.executescript(_GRAPH_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _sync_fts_locked(self, node: MemoryNode) -> None:
        self._conn.execute("DELETE FROM mg_nodes_fts WHERE node_id = ?", (node.id,))
        self._conn.execute(
            "INSERT INTO mg_nodes_fts (node_id, scope, title, detail, keywords, files) VALUES (?, ?, ?, ?, ?, ?)",
            (
                node.id,
                node.scope,
                node.title,
                node.detail,
                " ".join(node.keywords),
                " ".join(node.files),
            ),
        )

    def _upsert_node_locked(self, node: MemoryNode) -> None:
        self._conn.execute(
            """
            INSERT INTO mg_nodes (
                id, scope, run_id, thread_id, kind, status, title, detail,
                keywords_json, files_json, turns_json, confidence, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                status = excluded.status,
                title = excluded.title,
                detail = excluded.detail,
                keywords_json = excluded.keywords_json,
                files_json = excluded.files_json,
                turns_json = excluded.turns_json,
                confidence = excluded.confidence,
                updated_at = excluded.updated_at
            """,
            (
                node.id,
                node.scope,
                node.run_id,
                node.thread_id,
                node.kind,
                node.status,
                node.title,
                node.detail,
                json.dumps(list(node.keywords), ensure_ascii=False),
                json.dumps(list(node.files), ensure_ascii=False),
                json.dumps(list(node.source_turns)),
                node.confidence,
                node.created_at,
                node.updated_at,
            ),
        )
        self._sync_fts_locked(node)

    def _apply_add_node_locked(
        self,
        raw: Mapping[str, Any],
        *,
        scope: str,
        run_id: str,
        thread_id: str,
        now: str,
        fallback_turns: tuple[int, ...],
        alias_map: dict[str, str],
    ) -> MemoryNode | None:
        title = str(raw.get("title") or "").strip()[:160]
        if not title:
            return None
        raw_kind = str(raw.get("kind") or "finding").strip().lower()
        kind: NodeKind = cast(NodeKind, raw_kind if raw_kind in VALID_NODE_KINDS else "finding")
        raw_status = str(raw.get("status") or ("verified" if kind == "pitfall" else "active")).strip().lower()
        status: NodeStatus = cast(NodeStatus, raw_status if raw_status in VALID_NODE_STATUSES else "active")
        raw_conf = str(raw.get("confidence") or ("verified" if status in {"verified", "succeeded"} else "inferred")).strip().lower()
        conf: NodeConfidence = cast(NodeConfidence, raw_conf if raw_conf in VALID_CONFIDENCES else "inferred")
        detail = str(raw.get("detail") or "").strip()[:2000]
        keywords = _clean_str_tuple(raw.get("keywords"))
        files = _clean_str_tuple(raw.get("files"))
        turns = _clean_turns(raw.get("source_turns")) or fallback_turns
        ref = str(raw.get("ref") or raw.get("id") or "").strip()

        existing_row = (
            self._conn.execute(
                "SELECT * FROM mg_nodes WHERE run_id = ? AND kind = ? AND lower(title) = lower(?) LIMIT 1",
                (run_id, kind, title),
            ).fetchone()
            if run_id
            else None
        )
        if existing_row is not None:
            prev = _row_to_node(existing_row)
            if ref:
                alias_map[ref] = prev.id
            if prev.confidence == "human_verified":
                return None
            merged = MemoryNode(
                id=prev.id, scope=prev.scope, run_id=prev.run_id, thread_id=prev.thread_id,
                kind=prev.kind, status=status, title=prev.title, detail=detail or prev.detail,
                keywords=_clean_str_tuple([*prev.keywords, *keywords]),
                files=_clean_str_tuple([*prev.files, *files]),
                source_turns=tuple(sorted(set(prev.source_turns) | set(turns))[:40]),
                confidence=conf, created_at=prev.created_at, updated_at=now,
            )
            self._upsert_node_locked(merged)
            return merged

        nid = new_id("mn")
        node = MemoryNode(
            id=nid, scope=scope, run_id=run_id, thread_id=thread_id,
            kind=kind, status=status, title=title, detail=detail,
            keywords=keywords, files=files, source_turns=turns,
            confidence=conf, created_at=now, updated_at=now,
        )
        self._upsert_node_locked(node)
        if ref:
            alias_map[ref] = nid
        return node

    def _apply_update_node_locked(
        self, raw: Mapping[str, Any], *, now: str, alias_map: dict[str, str]
    ) -> MemoryNode | None:
        raw_id = str(raw.get("id") or "").strip()
        nid = alias_map.get(raw_id, raw_id)
        if not nid:
            return None
        row = self._conn.execute("SELECT * FROM mg_nodes WHERE id = ?", (nid,)).fetchone()
        if row is None:
            return None
        prev = _row_to_node(row)
        if prev.confidence == "human_verified":
            return None
        new_status_raw = str(raw.get("status") or prev.status).strip().lower()
        new_status: NodeStatus = cast(NodeStatus, new_status_raw if new_status_raw in VALID_NODE_STATUSES else prev.status)
        new_conf_raw = str(raw.get("confidence") or prev.confidence).strip().lower()
        new_conf: NodeConfidence = cast(NodeConfidence, new_conf_raw if new_conf_raw in VALID_CONFIDENCES else prev.confidence)
        extra_detail = str(raw.get("detail") or "").strip()
        extra_turns = _clean_turns(raw.get("source_turns"))
        merged = MemoryNode(
            id=prev.id, scope=prev.scope, run_id=prev.run_id, thread_id=prev.thread_id,
            kind=prev.kind, status=new_status,
            title=str(raw.get("title") or prev.title).strip()[:160] or prev.title,
            detail=extra_detail[:2000] if extra_detail else prev.detail,
            keywords=_clean_str_tuple([*prev.keywords, *_clean_str_tuple(raw.get("keywords"))]),
            files=_clean_str_tuple([*prev.files, *_clean_str_tuple(raw.get("files"))]),
            source_turns=tuple(sorted(set(prev.source_turns) | set(extra_turns))[:40]),
            confidence=new_conf, created_at=prev.created_at, updated_at=now,
        )
        self._upsert_node_locked(merged)
        return merged

    def _apply_edge_locked(
        self, raw: Mapping[str, Any], *, scope: str, now: str, alias_map: dict[str, str]
    ) -> tuple[MemoryEdge | None, MemoryNode | None]:
        raw_src = str(raw.get("src") or raw.get("src_id") or "").strip()
        raw_dst = str(raw.get("dst") or raw.get("dst_id") or "").strip()
        src_id = alias_map.get(raw_src, raw_src)
        dst_id = alias_map.get(raw_dst, raw_dst)
        if not src_id or not dst_id or src_id == dst_id:
            return None, None
        src_row = self._conn.execute("SELECT * FROM mg_nodes WHERE id = ?", (src_id,)).fetchone()
        dst_row = self._conn.execute("SELECT * FROM mg_nodes WHERE id = ?", (dst_id,)).fetchone()
        if src_row is None or dst_row is None:
            return None, None
        raw_ek = str(raw.get("kind") or "relates_to").strip().lower()
        ek: EdgeKind = cast(EdgeKind, raw_ek if raw_ek in VALID_EDGE_KINDS else "relates_to")
        # Auto-correct common LLM directional inversions (e.g. obstacle --blocked_by--> attempt).
        src_kind, dst_kind = str(src_row["kind"]), str(dst_row["kind"])
        if (
            (ek == "blocked_by" and src_kind == "obstacle" and dst_kind != "obstacle")
            or (ek == "spawns" and dst_kind == "goal" and src_kind != "goal")
            or (ek == "yields_pitfall" and src_kind == "pitfall" and dst_kind != "pitfall")
        ):
            src_id, dst_id = dst_id, src_id
            src_row, dst_row = dst_row, src_row
        note = str(raw.get("note") or "").strip()[:240]
        self._conn.execute(
            """
            INSERT INTO mg_edges (id, scope, src_id, dst_id, kind, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(src_id, dst_id, kind) DO UPDATE SET note = excluded.note
            """,
            (new_id("me"), scope, src_id, dst_id, ek, note, now),
        )
        edge_row = self._conn.execute(
            "SELECT * FROM mg_edges WHERE src_id = ? AND dst_id = ? AND kind = ?",
            (src_id, dst_id, ek),
        ).fetchone()
        edge = _row_to_edge(edge_row) if edge_row is not None else None
        refuted_node: MemoryNode | None = None
        if ek == "refutes":
            dst_node = _row_to_node(dst_row)
            if dst_node.confidence != "human_verified" and dst_node.status != "refuted":
                refuted_node = MemoryNode(
                    **{**dst_node.to_dict(), "keywords": dst_node.keywords, "files": dst_node.files,
                       "source_turns": dst_node.source_turns, "status": "refuted", "updated_at": now}
                )
                self._upsert_node_locked(refuted_node)
        return edge, refuted_node

    async def apply_patch(
        self,
        *,
        scope: str,
        run_id: str,
        thread_id: str,
        add_nodes: Sequence[Mapping[str, Any]] = (),
        update_nodes: Sequence[Mapping[str, Any]] = (),
        add_edges: Sequence[Mapping[str, Any]] = (),
        default_turns: Sequence[int] = (),
    ) -> tuple[list[MemoryNode], list[MemoryEdge]]:
        """Atomically apply an observer incremental patch (supporting local aliases and temporal refutation)."""
        def _op() -> tuple[list[MemoryNode], list[MemoryEdge]]:
            now = utc_now_iso()
            alias_map: dict[str, str] = {}
            touched_nodes: list[MemoryNode] = []
            created_edges: list[MemoryEdge] = []
            fallback_turns = _clean_turns(default_turns)

            with self._lock, self._conn:
                for raw in add_nodes:
                    node = self._apply_add_node_locked(
                        raw, scope=scope, run_id=run_id, thread_id=thread_id,
                        now=now, fallback_turns=fallback_turns, alias_map=alias_map,
                    )
                    if node is not None:
                        touched_nodes.append(node)
                for raw in update_nodes:
                    upd = self._apply_update_node_locked(raw, now=now, alias_map=alias_map)
                    if upd is not None:
                        touched_nodes.append(upd)
                for raw in add_edges:
                    edge, refuted = self._apply_edge_locked(raw, scope=scope, now=now, alias_map=alias_map)
                    if edge is not None:
                        created_edges.append(edge)
                    if refuted is not None:
                        touched_nodes.append(refuted)
            return touched_nodes, created_edges

        return await asyncio.to_thread(_op)

    async def annotate_node(
        self,
        node_id: str,
        *,
        status: str | None = None,
        confidence: str | None = None,
        kind: str | None = None,
        title: str | None = None,
        detail: str | None = None,
    ) -> MemoryNode:
        """Human-authoritative annotation (verify, refute, promote to pitfall, or edit)."""
        def _op() -> MemoryNode:
            with self._lock, self._conn:
                row = self._conn.execute("SELECT * FROM mg_nodes WHERE id = ?", (node_id,)).fetchone()
                if row is None:
                    raise KeyError(f"unknown memory node: {node_id}")
                prev = _row_to_node(row)
                next_kind: NodeKind = prev.kind
                if kind is not None:
                    if kind not in VALID_NODE_KINDS:
                        raise ValueError(f"invalid node kind: {kind!r}")
                    next_kind = cast(NodeKind, kind)
                next_status: NodeStatus = prev.status
                if status is not None:
                    if status not in VALID_NODE_STATUSES:
                        raise ValueError(f"invalid node status: {status!r}")
                    next_status = cast(NodeStatus, status)
                next_conf: NodeConfidence = prev.confidence
                if confidence is not None:
                    if confidence not in VALID_CONFIDENCES:
                        raise ValueError(f"invalid node confidence: {confidence!r}")
                    next_conf = cast(NodeConfidence, confidence)
                updated = MemoryNode(
                    id=prev.id,
                    scope=prev.scope,
                    run_id=prev.run_id,
                    thread_id=prev.thread_id,
                    kind=next_kind,
                    status=next_status,
                    title=(title.strip()[:160] if title is not None and title.strip() else prev.title),
                    detail=(detail.strip()[:2000] if detail is not None else prev.detail),
                    keywords=prev.keywords,
                    files=prev.files,
                    source_turns=prev.source_turns,
                    confidence=next_conf,
                    created_at=prev.created_at,
                    updated_at=utc_now_iso(),
                )
                self._upsert_node_locked(updated)
                return updated

        return await asyncio.to_thread(_op)

    async def delete_node(self, node_id: str) -> bool:
        def _op() -> bool:
            with self._lock, self._conn:
                cur = self._conn.execute("DELETE FROM mg_nodes WHERE id = ?", (node_id,))
                self._conn.execute("DELETE FROM mg_nodes_fts WHERE node_id = ?", (node_id,))
                return int(cur.rowcount) > 0

        return await asyncio.to_thread(_op)

    async def get_graph(
        self,
        *,
        scope: str | None = None,
        run_id: str | None = None,
        limit_nodes: int = 160,
    ) -> dict[str, Any]:
        def _op() -> dict[str, Any]:
            with self._lock:
                clauses: list[str] = []
                params: list[Any] = []
                if run_id:
                    clauses.append("run_id = ?")
                    params.append(run_id)
                elif scope:
                    clauses.append("scope = ?")
                    params.append(scope)
                where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                rows = self._conn.execute(
                    f"SELECT * FROM mg_nodes {where} ORDER BY created_at ASC LIMIT ?",
                    (*params, max(1, min(limit_nodes, 500))),
                ).fetchall()
                nodes = [_row_to_node(r) for r in rows]
                node_ids = [n.id for n in nodes]
                edges: list[MemoryEdge] = []
                if node_ids:
                    placeholders = ",".join("?" for _ in node_ids)
                    erows = self._conn.execute(
                        f"SELECT * FROM mg_edges WHERE src_id IN ({placeholders}) AND dst_id IN ({placeholders}) "
                        "ORDER BY created_at ASC",
                        (*node_ids, *node_ids),
                    ).fetchall()
                    edges = [_row_to_edge(r) for r in erows]
                return {
                    "scope": scope or "",
                    "run_id": run_id or "",
                    "nodes": [n.to_dict() for n in nodes],
                    "edges": [e.to_dict() for e in edges],
                }

        return await asyncio.to_thread(_op)

    async def search(
        self,
        query: str,
        *,
        scope: str | None = None,
        run_id: str | None = None,
        kinds: Iterable[str] | None = None,
        include_refuted: bool = True,
        limit: int = 10,
    ) -> dict[str, Any]:
        """Hybrid SQLite FTS5 + CJK/code substring search (zero embeddings, page-safe)."""
        bounded = max(1, min(int(limit), 30))

        def _op() -> dict[str, Any]:
            with self._lock:
                fts_ranks: dict[str, float] = {}
                fts_q = _fts_query(query)
                if fts_q:
                    with contextlib.suppress(sqlite3.OperationalError):
                        for r in self._conn.execute(
                            "SELECT node_id, bm25(mg_nodes_fts) AS rnk FROM mg_nodes_fts WHERE mg_nodes_fts MATCH ? LIMIT 80",
                            (fts_q,),
                        ).fetchall():
                            fts_ranks[str(r["node_id"])] = float(r["rnk"])

                clauses: list[str] = []
                params: list[Any] = []
                if run_id:
                    clauses.append("run_id = ?")
                    params.append(run_id)
                elif scope:
                    clauses.append("scope = ?")
                    params.append(scope)
                valid_kinds = [k for k in (kinds or ()) if k in VALID_NODE_KINDS]
                if valid_kinds:
                    placeholders = ",".join("?" for _ in valid_kinds)
                    clauses.append(f"kind IN ({placeholders})")
                    params.extend(valid_kinds)
                if not include_refuted:
                    clauses.append("status != 'refuted'")
                where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                rows = self._conn.execute(
                    f"SELECT * FROM mg_nodes {where} ORDER BY updated_at DESC LIMIT 300",
                    params,
                ).fetchall()
                nodes = [_row_to_node(r) for r in rows]

                clean_q = query.strip()
                scored: list[tuple[float, MemoryNode]] = []
                for node in nodes:
                    if not clean_q:
                        scored.append((1.0 + (2.0 if node.kind == "pitfall" else 0.0), node))
                        continue
                    sc = _score_node(node, clean_q, fts_ranks.get(node.id))
                    if sc > 0:
                        scored.append((sc, node))
                scored.sort(key=lambda item: (item[0], item[1].updated_at), reverse=True)
                total = len(scored)
                picked = [n.to_dict() for _, n in scored[:bounded]]
                return {
                    "query": clean_q,
                    "scope": scope or "all",
                    "returned": len(picked),
                    "total_matches": total,
                    "has_more": total > bounded,
                    "nodes": picked,
                }

        return await asyncio.to_thread(_op)

    async def trace(self, node_id: str, *, depth: int = 1) -> dict[str, Any]:
        """Walk 1-2 hops around `node_id` to return its full causal neighborhood."""
        hops = max(1, min(int(depth), 2))

        def _op() -> dict[str, Any]:
            with self._lock:
                root_row = self._conn.execute("SELECT * FROM mg_nodes WHERE id = ?", (node_id,)).fetchone()
                if root_row is None:
                    raise KeyError(f"unknown memory node: {node_id}")
                nodes_by_id: dict[str, MemoryNode] = {node_id: _row_to_node(root_row)}
                edges_by_id: dict[str, MemoryEdge] = {}
                frontier: deque[tuple[str, int]] = deque([(node_id, 0)])
                visited: set[str] = {node_id}

                while frontier:
                    cur, dist = frontier.popleft()
                    if dist >= hops:
                        continue
                    erows = self._conn.execute(
                        "SELECT * FROM mg_edges WHERE src_id = ? OR dst_id = ? LIMIT 40",
                        (cur, cur),
                    ).fetchall()
                    for er in erows:
                        edge = _row_to_edge(er)
                        edges_by_id[edge.id] = edge
                        nxt = edge.dst_id if edge.src_id == cur else edge.src_id
                        if nxt not in visited:
                            visited.add(nxt)
                            nrow = self._conn.execute("SELECT * FROM mg_nodes WHERE id = ?", (nxt,)).fetchone()
                            if nrow is not None:
                                nodes_by_id[nxt] = _row_to_node(nrow)
                                frontier.append((nxt, dist + 1))

                return {
                    "root": nodes_by_id[node_id].to_dict(),
                    "nodes": [n.to_dict() for n in nodes_by_id.values()],
                    "edges": [e.to_dict() for e in edges_by_id.values()],
                }

        return await asyncio.to_thread(_op)

    async def build_directory_hook(self, scope: str, *, max_items: int = 8) -> str:
        """Build an ultra-compact (~150-token) Block-2 index hook of verified pitfalls & key findings."""
        def _op() -> str:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT * FROM mg_nodes
                    WHERE scope = ? AND status != 'superseded'
                    ORDER BY
                        CASE confidence WHEN 'human_verified' THEN 0 WHEN 'verified' THEN 1 ELSE 2 END,
                        CASE kind WHEN 'pitfall' THEN 0 WHEN 'finding' THEN 1 WHEN 'obstacle' THEN 2 ELSE 3 END,
                        updated_at DESC
                    LIMIT ?
                    """,
                    (scope, max(1, min(max_items, 12))),
                ).fetchall()
                if not rows:
                    return ""
                nodes = [_row_to_node(r) for r in rows]
                total_nodes = int(
                    self._conn.execute("SELECT COUNT(*) FROM mg_nodes WHERE scope = ?", (scope,)).fetchone()[0]
                )
                lines = [
                    f"[Shared Memory Graph Index · {total_nodes} nodes in {scope} — "
                    "use `memory_search` / `memory_trace` for details, causal history, or ruled-out paths]"
                ]
                for n in nodes:
                    tag = f"{n.kind}/{n.status}"
                    if n.confidence == "human_verified":
                        tag += "/HUMAN"
                    lines.append(f"- [{n.id}] ({tag}) {n.title}")
                return "\n".join(lines)

        return await asyncio.to_thread(_op)

    async def summarize_counts(self, *, scope: str | None = None, run_id: str | None = None) -> dict[str, int]:
        def _op() -> dict[str, int]:
            with self._lock:
                clauses: list[str] = []
                params: list[Any] = []
                if run_id:
                    clauses.append("run_id = ?")
                    params.append(run_id)
                elif scope:
                    clauses.append("scope = ?")
                    params.append(scope)
                where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                total = int(self._conn.execute(f"SELECT COUNT(*) FROM mg_nodes {where}", params).fetchone()[0])
                pitfalls = int(
                    self._conn.execute(
                        f"SELECT COUNT(*) FROM mg_nodes {where}{' AND ' if where else 'WHERE '}kind = 'pitfall'",
                        params,
                    ).fetchone()[0]
                )
                deviations = int(
                    self._conn.execute(
                        f"SELECT COUNT(*) FROM mg_nodes {where}{' AND ' if where else 'WHERE '}status = 'deviated'",
                        params,
                    ).fetchone()[0]
                )
                obstacles = int(
                    self._conn.execute(
                        f"SELECT COUNT(*) FROM mg_nodes {where}{' AND ' if where else 'WHERE '}kind = 'obstacle'",
                        params,
                    ).fetchone()[0]
                )
                return {
                    "node_count": total,
                    "pitfall_count": pitfalls,
                    "deviation_count": deviations,
                    "obstacle_count": obstacles,
                }

        return await asyncio.to_thread(_op)
