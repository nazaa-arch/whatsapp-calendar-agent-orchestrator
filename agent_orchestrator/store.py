"""Persistent SQLite task queue and conversation memory store."""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TaskRecord:
    task_id: str
    channel: str
    recipient: str
    action: str
    payload: Dict[str, Any]
    status: str
    scheduled_for: str
    created_at: str
    updated_at: str
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    attempts: int = 0


class SQLiteOrchestratorStore:
    """Zero-dependency SQLite store for agent tasks and conversation memory."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    scheduled_for TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    result_json TEXT,
                    error TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_status_sched ON tasks(status, scheduled_for)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_session ON memory(session_id, id)"
            )

    def close(self) -> None:
        self._conn.close()

    def enqueue_task(
        self,
        channel: str,
        recipient: str,
        action: str,
        payload: Dict[str, Any],
        scheduled_for: Optional[str] = None,
    ) -> TaskRecord:
        now = _utc_now()
        task_id = f"tsk_{uuid.uuid4().hex[:10]}"
        sched = scheduled_for or now
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO tasks (
                    task_id, channel, recipient, action, payload_json,
                    status, scheduled_for, created_at, updated_at, attempts
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, 0)
                """,
                (task_id, channel, recipient, action, json.dumps(payload), sched, now, now),
            )
        return self.get_task(task_id)  # type: ignore[return-value]

    def _row_to_task(self, row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            task_id=row["task_id"],
            channel=row["channel"],
            recipient=row["recipient"],
            action=row["action"],
            payload=json.loads(row["payload_json"]),
            status=row["status"],
            scheduled_for=row["scheduled_for"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            result=json.loads(row["result_json"]) if row["result_json"] else None,
            error=row["error"],
            attempts=row["attempts"],
        )

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        row = self._conn.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        return self._row_to_task(row) if row else None

    def list_tasks(self, status: Optional[str] = None, limit: int = 100) -> List[TaskRecord]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def fetch_due_tasks(self, as_of: Optional[str] = None, limit: int = 20) -> List[TaskRecord]:
        cutoff = as_of or _utc_now()
        rows = self._conn.execute(
            """
            SELECT * FROM tasks
            WHERE status = 'pending' AND scheduled_for <= ?
            ORDER BY scheduled_for ASC
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def mark_completed(self, task_id: str, result: Dict[str, Any]) -> None:
        now = _utc_now()
        with self._conn:
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'completed', result_json = ?, error = NULL,
                    attempts = attempts + 1, updated_at = ?
                WHERE task_id = ?
                """,
                (json.dumps(result), now, task_id),
            )

    def mark_failed(self, task_id: str, error: str, max_attempts: int = 3) -> None:
        now = _utc_now()
        task = self.get_task(task_id)
        if not task:
            return
        next_attempts = task.attempts + 1
        next_status = "failed" if next_attempts >= max_attempts else "pending"
        with self._conn:
            self._conn.execute(
                """
                UPDATE tasks
                SET status = ?, error = ?, attempts = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (next_status, error, next_attempts, now, task_id),
            )

    def append_memory(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> int:
        now = _utc_now()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO memory (session_id, role, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, role, content, json.dumps(metadata or {}), now),
            )
            return int(cur.lastrowid)

    def get_memory(self, session_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT id, session_id, role, content, metadata_json, created_at
            FROM memory
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (session_id, limit),
        ).fetchall()
        items = [
            {
                "id": r["id"],
                "session_id": r["session_id"],
                "role": r["role"],
                "content": r["content"],
                "metadata": json.loads(r["metadata_json"]),
                "created_at": r["created_at"],
            }
            for r in reversed(rows)
        ]
        return items
