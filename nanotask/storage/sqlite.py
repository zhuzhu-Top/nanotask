"""Minimal 6-table SQLiteStore: zero mixins, WAL durability, and optimistic-locked pack_state."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import queue
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from nanotask.core.events import EventKind, RunEvent
from nanotask.core.types import Checkpoint, RunState, RunStatus, utc_now_iso
from nanotask.storage.memory import OptimisticLockError

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    host_id TEXT NOT NULL DEFAULT 'local',
    name TEXT NOT NULL,
    root_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    parent_thread_id TEXT,
    fork_event_seq INTEGER,
    title TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    parent_run_id TEXT,
    status TEXT NOT NULL,
    outcome TEXT,
    turn INTEGER NOT NULL DEFAULT 0,
    resume_gen INTEGER NOT NULL DEFAULT 0,
    spec_json TEXT NOT NULL DEFAULT '{}',
    final_text TEXT NOT NULL DEFAULT '',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS checkpoints (
    run_id TEXT NOT NULL,
    turn INTEGER NOT NULL,
    event_seq INTEGER NOT NULL,
    status TEXT NOT NULL,
    state_json TEXT NOT NULL,
    context_manifest_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, turn)
);

CREATE TABLE IF NOT EXISTS pack_state (
    scope_type TEXT NOT NULL,
    scope_id TEXT NOT NULL,
    pack_name TEXT NOT NULL,
    key TEXT NOT NULL,
    version INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope_type, scope_id, pack_name, key)
);

CREATE INDEX IF NOT EXISTS idx_runs_thread ON runs(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_threads_ws ON threads(workspace_id, updated_at);
"""


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SQLiteStore:
    """WAL-concurrent 6-table SQLite store with reader/writer separation and monotonic event seq cache."""

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        max_active_checkpoints: int = 5,
        reader_pool_size: int = 4,
    ) -> None:
        self.path = str(path)
        self._max_active_checkpoints = max(1, max_active_checkpoints)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._run_seqs: dict[str, int] = {}
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            self._conn.executescript(SCHEMA_V2)
        self._read_conns: list[sqlite3.Connection] = []
        self._read_pool: queue.LifoQueue[sqlite3.Connection] | None = None
        if self.path != ":memory:" and reader_pool_size > 0:
            pool: queue.LifoQueue[sqlite3.Connection] = queue.LifoQueue(maxsize=reader_pool_size)
            for _ in range(reader_pool_size):
                rc = sqlite3.connect(self.path, check_same_thread=False)
                rc.row_factory = sqlite3.Row
                rc.execute("PRAGMA query_only = ON")
                rc.execute("PRAGMA busy_timeout = 5000")
                rc.execute("PRAGMA synchronous = NORMAL")
                self._read_conns.append(rc)
                pool.put(rc)
            self._read_pool = pool

    @contextlib.contextmanager
    def _reader(self) -> Iterator[sqlite3.Connection]:
        """Borrow a dedicated read-only WAL connection without blocking on the writer lock."""
        if self._read_pool is None:
            with self._lock:
                yield self._conn
            return
        conn = self._read_pool.get()
        try:
            yield conn
        finally:
            self._read_pool.put(conn)

    def close(self) -> None:
        with self._lock:
            self._conn.close()
            for rc in self._read_conns:
                with contextlib.suppress(Exception):
                    rc.close()
            self._read_conns.clear()
            self._read_pool = None
            self._run_seqs.clear()

    # -- Workspace & Thread management --------------------------------------

    async def upsert_workspace(
        self,
        workspace_id: str,
        *,
        name: str,
        root_path: str,
        host_id: str = "local",
        meta: dict[str, Any] | None = None,
    ) -> None:
        def _op() -> None:
            now = utc_now_iso()
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO workspaces (id, host_id, name, root_path, created_at, meta_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        host_id = excluded.host_id,
                        name = excluded.name,
                        root_path = excluded.root_path,
                        meta_json = excluded.meta_json
                    """,
                    (workspace_id, host_id, name, root_path, now, _canonical_json(meta or {})),
                )

        await asyncio.to_thread(_op)

    async def list_workspaces(self) -> list[dict[str, Any]]:
        def _op() -> list[dict[str, Any]]:
            with self._reader() as conn:
                rows = conn.execute("SELECT * FROM workspaces ORDER BY created_at, rowid").fetchall()
            return [
                {
                    "id": r["id"],
                    "host_id": r["host_id"],
                    "name": r["name"],
                    "root_path": r["root_path"],
                    "created_at": r["created_at"],
                    "meta": json.loads(r["meta_json"]),
                }
                for r in rows
            ]

        return await asyncio.to_thread(_op)

    async def upsert_thread(
        self,
        thread_id: str,
        *,
        workspace_id: str,
        title: str = "",
        parent_thread_id: str | None = None,
        fork_event_seq: int | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        def _op() -> None:
            now = utc_now_iso()
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO threads (
                        id, workspace_id, parent_thread_id, fork_event_seq,
                        title, config_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        workspace_id = excluded.workspace_id,
                        title = excluded.title,
                        config_json = excluded.config_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        thread_id,
                        workspace_id,
                        parent_thread_id,
                        fork_event_seq,
                        title,
                        _canonical_json(config or {}),
                        now,
                        now,
                    ),
                )

        await asyncio.to_thread(_op)

    async def list_threads(self, workspace_id: str | None = None) -> list[dict[str, Any]]:
        def _op() -> list[dict[str, Any]]:
            with self._reader() as conn:
                if workspace_id is None:
                    rows = conn.execute("SELECT * FROM threads ORDER BY updated_at DESC, rowid DESC").fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM threads WHERE workspace_id = ? ORDER BY updated_at DESC, rowid DESC",
                        (workspace_id,),
                    ).fetchall()
            return [
                {
                    "id": r["id"],
                    "workspace_id": r["workspace_id"],
                    "parent_thread_id": r["parent_thread_id"],
                    "fork_event_seq": r["fork_event_seq"],
                    "title": r["title"],
                    "config": json.loads(r["config_json"]),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

        return await asyncio.to_thread(_op)

    async def delete_runs(self, run_ids: list[str]) -> None:
        if not run_ids:
            return

        def _op() -> None:
            with self._lock, self._conn:
                for rid in run_ids:
                    self._conn.execute("DELETE FROM events WHERE run_id = ?", (rid,))
                    self._conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (rid,))
                    self._conn.execute("DELETE FROM runs WHERE id = ?", (rid,))
                    self._run_seqs.pop(rid, None)

        await asyncio.to_thread(_op)

    async def delete_thread_and_runs(self, thread_id: str) -> None:
        def _op() -> None:
            with self._lock, self._conn:
                run_rows = self._conn.execute(
                    "SELECT id FROM runs WHERE thread_id = ?", (thread_id,)
                ).fetchall()
                for row in run_rows:
                    rid = str(row["id"])
                    self._conn.execute("DELETE FROM events WHERE run_id = ?", (rid,))
                    self._conn.execute("DELETE FROM checkpoints WHERE run_id = ?", (rid,))
                    self._run_seqs.pop(rid, None)
                self._conn.execute("DELETE FROM runs WHERE thread_id = ?", (thread_id,))
                self._conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))

        await asyncio.to_thread(_op)

    # -- Core Store Protocol ------------------------------------------------

    async def append_event(
        self, run_id: str, kind: EventKind, payload: dict[str, Any]
    ) -> RunEvent:
        def _op() -> RunEvent:
            now = utc_now_iso()
            encoded = json.dumps(payload, ensure_ascii=False)
            with self._lock, self._conn:
                cur_seq = self._run_seqs.get(run_id)
                if cur_seq is None:
                    row = self._conn.execute(
                        "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM events WHERE run_id = ?",
                        (run_id,),
                    ).fetchone()
                    cur_seq = int(row["max_seq"])
                next_seq = cur_seq + 1
                self._conn.execute(
                    "INSERT INTO events (run_id, seq, kind, payload_json, created_at) VALUES (?, ?, ?, ?, ?)",
                    (run_id, next_seq, kind.value, encoded, now),
                )
                self._run_seqs[run_id] = next_seq
            return RunEvent(run_id=run_id, seq=next_seq, kind=kind, payload=payload, timestamp=now)

        return await asyncio.to_thread(_op)

    async def list_events(self, run_id: str, *, after_seq: int = 0) -> list[RunEvent]:
        def _op() -> list[RunEvent]:
            with self._reader() as conn:
                rows = conn.execute(
                    "SELECT run_id, seq, kind, payload_json, created_at FROM events "
                    "WHERE run_id = ? AND seq > ? ORDER BY seq ASC",
                    (run_id, after_seq),
                ).fetchall()
            return [
                RunEvent(
                    run_id=str(r["run_id"]),
                    seq=int(r["seq"]),
                    kind=EventKind(r["kind"]),
                    payload=dict(json.loads(r["payload_json"])),
                    timestamp=str(r["created_at"]),
                )
                for r in rows
            ]

        return await asyncio.to_thread(_op)

    async def save_checkpoint(self, checkpoint: Checkpoint) -> None:
        def _op() -> None:
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO checkpoints (
                        run_id, turn, event_seq, status, state_json, context_manifest_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, turn) DO UPDATE SET
                        event_seq = excluded.event_seq,
                        status = excluded.status,
                        state_json = excluded.state_json,
                        context_manifest_json = excluded.context_manifest_json,
                        created_at = excluded.created_at
                    """,
                    (
                        checkpoint.run_id,
                        checkpoint.turn,
                        checkpoint.event_seq,
                        checkpoint.status.value,
                        _canonical_json(checkpoint.state_snapshot),
                        _canonical_json(checkpoint.context_manifest),
                        checkpoint.created_at,
                    ),
                )
                self._conn.execute(
                    """
                    DELETE FROM checkpoints
                    WHERE run_id = ? AND turn NOT IN (
                        SELECT turn FROM checkpoints WHERE run_id = ? ORDER BY turn DESC LIMIT ?
                    )
                    """,
                    (checkpoint.run_id, checkpoint.run_id, self._max_active_checkpoints),
                )

        await asyncio.to_thread(_op)

    async def load_latest_checkpoint(self, run_id: str) -> Checkpoint | None:
        def _op() -> Checkpoint | None:
            with self._reader() as conn:
                row = conn.execute(
                    "SELECT * FROM checkpoints WHERE run_id = ? ORDER BY turn DESC LIMIT 1",
                    (run_id,),
                ).fetchone()
            if row is None:
                return None
            return Checkpoint(
                run_id=str(row["run_id"]),
                turn=int(row["turn"]),
                event_seq=int(row["event_seq"]),
                status=RunStatus(row["status"]),
                state_snapshot=dict(json.loads(row["state_json"])),
                context_manifest=dict(json.loads(row["context_manifest_json"])),
                created_at=str(row["created_at"]),
            )

        return await asyncio.to_thread(_op)

    async def save_run_summary(self, state: RunState) -> None:
        def _op() -> None:
            now = utc_now_iso()
            with self._lock, self._conn:
                self._conn.execute(
                    """
                    INSERT INTO runs (
                        id, thread_id, parent_run_id, status, outcome, turn, resume_gen,
                        spec_json, final_text, error, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        status = excluded.status,
                        outcome = excluded.outcome,
                        turn = excluded.turn,
                        resume_gen = excluded.resume_gen,
                        final_text = excluded.final_text,
                        error = excluded.error,
                        updated_at = excluded.updated_at
                    """,
                    (
                        state.run_id,
                        state.thread_id,
                        state.parent_run_id,
                        state.status.value,
                        state.outcome.value if state.outcome else None,
                        state.turn,
                        state.resume_generation,
                        "{}",
                        state.final_text,
                        state.error,
                        now,
                        now,
                    ),
                )
                if state.is_terminal:
                    self._conn.execute(
                        """
                        DELETE FROM checkpoints
                        WHERE run_id = ? AND turn < (
                            SELECT COALESCE(MAX(turn), -1) FROM checkpoints WHERE run_id = ?
                        )
                        """,
                        (state.run_id, state.run_id),
                    )
                    self._run_seqs.pop(state.run_id, None)

        await asyncio.to_thread(_op)

    async def get_run_summary(self, run_id: str) -> dict[str, Any] | None:
        def _op() -> dict[str, Any] | None:
            with self._reader() as conn:
                row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return dict(row) if row is not None else None

        return await asyncio.to_thread(_op)

    async def list_runs(self, thread_id: str | None = None) -> list[dict[str, Any]]:
        def _op() -> list[dict[str, Any]]:
            with self._reader() as conn:
                if thread_id is None:
                    rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC, rowid DESC").fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM runs WHERE thread_id = ? ORDER BY created_at DESC, rowid DESC",
                        (thread_id,),
                    ).fetchall()
            return [dict(r) for r in rows]

        return await asyncio.to_thread(_op)

    async def mark_active_runs_interrupted(self) -> int:
        """Mark runs whose queued or running tasks did not survive server restart, preserving turn & final_text."""
        def _op() -> int:
            now = utc_now_iso()
            with self._lock, self._conn:
                rows = self._conn.execute(
                    "SELECT id, turn, final_text FROM runs WHERE status IN (?, ?)",
                    (RunStatus.RUNNING.value, RunStatus.QUEUED.value),
                ).fetchall()
                for row in rows:
                    rid = str(row["id"])
                    cp = self._conn.execute(
                        "SELECT COALESCE(MAX(turn), 0) FROM checkpoints WHERE run_id = ?", (rid,)
                    ).fetchone()
                    ev_turn = self._conn.execute(
                        "SELECT COALESCE(MAX(CAST(json_extract(payload_json, '$.turn') AS INTEGER)), 0) "
                        "FROM events WHERE run_id = ? AND kind = ?",
                        (rid, EventKind.TURN_STARTED.value),
                    ).fetchone()
                    recovered_turn = max(int(row["turn"]), int(cp[0]), int(ev_turn[0]))
                    recovered_text = str(row["final_text"] or "")
                    if not recovered_text:
                        last_mc = self._conn.execute(
                            "SELECT seq, json_extract(payload_json, '$.text') AS txt "
                            "FROM events WHERE run_id = ? AND kind = ? ORDER BY seq DESC LIMIT 1",
                            (rid, EventKind.MODEL_COMPLETED.value),
                        ).fetchone()
                        if last_mc is not None and last_mc["txt"]:
                            later_tool = self._conn.execute(
                                "SELECT 1 FROM events WHERE run_id = ? AND seq > ? AND kind = ? LIMIT 1",
                                (rid, int(last_mc["seq"]), EventKind.TOOL_STARTED.value),
                            ).fetchone()
                            if later_tool is None:
                                recovered_text = str(last_mc["txt"])
                    self._conn.execute(
                        "UPDATE runs SET status = ?, outcome = ?, turn = ?, final_text = ?, updated_at = ? WHERE id = ?",
                        (RunStatus.INTERRUPTED.value, "interrupted", recovered_turn, recovered_text, now, rid),
                    )
                return len(rows)

        return await asyncio.to_thread(_op)

    async def get_pack_state(
        self, scope_type: str, scope_id: str, pack_name: str, key: str
    ) -> tuple[int, dict[str, Any]] | None:
        def _op() -> tuple[int, dict[str, Any]] | None:
            with self._reader() as conn:
                row = conn.execute(
                    "SELECT version, value_json FROM pack_state "
                    "WHERE scope_type = ? AND scope_id = ? AND pack_name = ? AND key = ?",
                    (scope_type, scope_id, pack_name, key),
                ).fetchone()
            if row is None:
                return None
            return int(row["version"]), dict(json.loads(row["value_json"]))

        return await asyncio.to_thread(_op)

    async def set_pack_state(
        self,
        scope_type: str,
        scope_id: str,
        pack_name: str,
        key: str,
        value: dict[str, Any],
        *,
        expected_version: int | None = None,
    ) -> int:
        def _op() -> int:
            now = utc_now_iso()
            encoded = _canonical_json(value)
            digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            with self._lock, self._conn:
                row = self._conn.execute(
                    "SELECT version FROM pack_state "
                    "WHERE scope_type = ? AND scope_id = ? AND pack_name = ? AND key = ?",
                    (scope_type, scope_id, pack_name, key),
                ).fetchone()
                cur_ver = int(row["version"]) if row is not None else 0
                if expected_version is not None and cur_ver != expected_version:
                    raise OptimisticLockError(
                        f"pack_state conflict ({scope_type}:{scope_id}:{pack_name}:{key}): "
                        f"expected v{expected_version}, got v{cur_ver}"
                    )
                next_ver = cur_ver + 1
                self._conn.execute(
                    """
                    INSERT INTO pack_state (
                        scope_type, scope_id, pack_name, key, version, sha256, value_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(scope_type, scope_id, pack_name, key) DO UPDATE SET
                        version = excluded.version,
                        sha256 = excluded.sha256,
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (scope_type, scope_id, pack_name, key, next_ver, digest, encoded, now),
                )
                return next_ver

        return await asyncio.to_thread(_op)

    # -- Maintenance --------------------------------------------------------

    async def stats(self) -> dict[str, int]:
        def _op() -> dict[str, int]:
            with self._reader() as conn:
                counts = {}
                for tbl in ("workspaces", "threads", "runs", "events", "checkpoints", "pack_state"):
                    row = conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()
                    counts[tbl] = int(row["c"])
                return counts

        return await asyncio.to_thread(_op)

    async def prune_old_checkpoints(self, *, keep_per_run: int = 1) -> int:
        """Delete superseded checkpoint snapshots for finished runs, keeping the latest `keep_per_run`."""
        keep = max(1, keep_per_run)

        def _op() -> int:
            with self._lock, self._conn:
                cur = self._conn.execute(
                    """
                    DELETE FROM checkpoints
                    WHERE run_id IN (
                        SELECT id FROM runs WHERE status IN ('completed', 'failed', 'cancelled', 'interrupted')
                    ) AND rowid NOT IN (
                        SELECT c.rowid FROM checkpoints c
                        WHERE (
                            SELECT COUNT(*) FROM checkpoints c2
                            WHERE c2.run_id = c.run_id AND c2.turn > c.turn
                        ) < ?
                    )
                    """,
                    (keep,),
                )
                return int(cur.rowcount)

        return await asyncio.to_thread(_op)

    async def prune_stream_deltas(self) -> int:
        def _op() -> int:
            with self._lock, self._conn:
                cur = self._conn.execute(
                    """
                    DELETE FROM events
                    WHERE kind = ? AND run_id IN (
                        SELECT id FROM runs WHERE status IN ('completed', 'failed', 'cancelled', 'interrupted')
                    )
                    """,
                    (EventKind.MODEL_DELTA.value,),
                )
                return int(cur.rowcount)

        return await asyncio.to_thread(_op)

    async def wal_checkpoint(self) -> tuple[int, int, int]:
        def _op() -> tuple[int, int, int]:
            with self._lock:
                row = self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
                return (int(row[0]), int(row[1]), int(row[2]))

        return await asyncio.to_thread(_op)

    async def vacuum(self) -> None:
        def _op() -> None:
            with self._lock:
                self._conn.execute("VACUUM")

        await asyncio.to_thread(_op)
