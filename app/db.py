"""SQLite persistence: runs, trace steps, durable memory and approvals."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from typing import Any, Iterable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    status TEXT NOT NULL,
    result_json TEXT,
    error TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    agent TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS steps_run ON steps(run_id, idx);
CREATE TABLE IF NOT EXISTS memory (
    record_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    title TEXT NOT NULL,
    note TEXT NOT NULL,
    source_url TEXT,
    content_hash TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    decided_at REAL
);
"""


class Store:
    """Small thread-safe wrapper around one SQLite file."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ---- runs -----------------------------------------------------------
    def create_run(self, goal: str) -> str:
        run_id = "run_" + uuid.uuid4().hex[:12]
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO runs (id, goal, status, created_at, updated_at) VALUES (?,?,?,?,?)",
                (run_id, goal, "queued", now, now),
            )
            self._conn.commit()
        return run_id

    def set_status(self, run_id: str, status: str, result: dict | None = None, error: str | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE runs SET status=?, result_json=?, error=?, updated_at=? WHERE id=?",
                (status, json.dumps(result) if result is not None else None, error, time.time(), run_id),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "goal": row["goal"],
            "status": row["status"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_runs(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, goal, status, created_at, updated_at FROM runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---- trace ----------------------------------------------------------
    def add_step(self, run_id: str, idx: int, agent: str, kind: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO steps (run_id, idx, agent, kind, payload_json, created_at) VALUES (?,?,?,?,?,?)",
                (run_id, idx, agent, kind, json.dumps(payload, default=str), time.time()),
            )
            self._conn.commit()

    def get_steps(self, run_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT idx, agent, kind, payload_json, created_at FROM steps WHERE run_id=? ORDER BY idx, id",
                (run_id,),
            ).fetchall()
        return [
            {
                "idx": r["idx"],
                "agent": r["agent"],
                "kind": r["kind"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ---- memory ---------------------------------------------------------
    @staticmethod
    def _hash(title: str, note: str, source_url: str | None) -> str:
        blob = "|".join([title.strip().lower(), note.strip().lower(), (source_url or "").strip().lower()])
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def remember(self, run_id: str, title: str, note: str, source_url: str | None = None) -> dict:
        """Store a record once. A repeat of the same content is a no-op."""
        content_hash = self._hash(title, note, source_url)
        record_id = "rec_" + content_hash[:12]
        with self._lock:
            existing = self._conn.execute(
                "SELECT record_id FROM memory WHERE content_hash=?", (content_hash,)
            ).fetchone()
            if existing is not None:
                return {"stored": False, "record_id": existing["record_id"], "reason": "duplicate"}
            self._conn.execute(
                "INSERT INTO memory (record_id, run_id, title, note, source_url, content_hash, created_at)"
                " VALUES (?,?,?,?,?,?,?)",
                (record_id, run_id, title, note, source_url, content_hash, time.time()),
            )
            self._conn.commit()
        return {"stored": True, "record_id": record_id}

    def recall(self, query: str, limit: int = 5) -> list[dict]:
        needle = f"%{query.strip().lower()}%"
        with self._lock:
            rows = self._conn.execute(
                "SELECT record_id, title, note, source_url FROM memory"
                " WHERE lower(title) LIKE ? OR lower(note) LIKE ?"
                " ORDER BY created_at DESC LIMIT ?",
                (needle, needle, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def memory_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT count(*) FROM memory").fetchone()[0])

    # ---- approvals ------------------------------------------------------
    def create_approval(self, run_id: str, tool: str, args: dict) -> str:
        approval_id = "apr_" + uuid.uuid4().hex[:10]
        with self._lock:
            self._conn.execute(
                "INSERT INTO approvals (id, run_id, tool, args_json, status, created_at) VALUES (?,?,?,?,?,?)",
                (approval_id, run_id, tool, json.dumps(args, default=str), "pending", time.time()),
            )
            self._conn.commit()
        return approval_id

    def decide_approval(self, approval_id: str, approved: bool) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE approvals SET status=?, decided_at=? WHERE id=?",
                ("approved" if approved else "rejected", time.time(), approval_id),
            )
            self._conn.commit()
        return {"id": approval_id, "status": "approved" if approved else "rejected", "run_id": row["run_id"]}

    def pending_approvals(self, run_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, tool, args_json, status, created_at FROM approvals WHERE run_id=? ORDER BY created_at",
                (run_id,),
            ).fetchall()
        return [
            {"id": r["id"], "tool": r["tool"], "args": json.loads(r["args_json"]), "status": r["status"], "created_at": r["created_at"]}
            for r in rows
        ]
