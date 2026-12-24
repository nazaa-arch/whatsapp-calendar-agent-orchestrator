"""Persistent SQLite store for tasks, memory, alert state, and idempotent schedules."""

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


@dataclass
class ScheduleRecord:
    schedule_id: str
    name: str
    category: str
    recurrence: str
    timezone_name: str
    time_of_day: Optional[str]
    days_of_week: List[int]
    interval_minutes: Optional[int]
    run_at: Optional[str]
    reminder_offset_minutes: int
    severity: str
    template: str
    recipients: Dict[str, str]
    payload: Dict[str, Any]
    enabled: bool
    created_at: str
    updated_at: str


class SQLiteOrchestratorStore:
    """SQLite store for tasks, memory, alert dedup/cooldown audit, and schedules."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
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
                """
                CREATE TABLE IF NOT EXISTS alert_fingerprints (
                    dedup_key TEXT PRIMARY KEY,
                    rule_key TEXT NOT NULL,
                    first_seen_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL,
                    last_sent_at REAL,
                    hit_count INTEGER NOT NULL DEFAULT 1,
                    suppressed_count INTEGER NOT NULL DEFAULT 0,
                    escalated INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rule_cooldowns (
                    rule_key TEXT PRIMARY KEY,
                    last_sent_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alert_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    alert_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    dedup_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    delivered_channel TEXT,
                    attempted_channels_json TEXT NOT NULL DEFAULT '[]',
                    external_id TEXT,
                    failover_used INTEGER NOT NULL DEFAULT 0,
                    escalated INTEGER NOT NULL DEFAULT 0,
                    reason TEXT,
                    formatted_message TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schedules (
                    schedule_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    recurrence TEXT NOT NULL,
                    timezone_name TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                    time_of_day TEXT,
                    days_of_week_json TEXT NOT NULL DEFAULT '[]',
                    interval_minutes INTEGER,
                    run_at TEXT,
                    reminder_offset_minutes INTEGER NOT NULL DEFAULT 0,
                    severity TEXT NOT NULL DEFAULT 'info',
                    template TEXT NOT NULL DEFAULT 'generic',
                    recipients_json TEXT NOT NULL DEFAULT '{}',
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schedule_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schedule_id TEXT NOT NULL,
                    occurrence_key TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    delivered_channel TEXT,
                    external_id TEXT,
                    dispatched_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tasks_status_sched ON tasks(status, scheduled_for)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_session ON memory(session_id, id)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alert_deliveries_created ON alert_deliveries(id DESC)"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_schedule_deliveries_sched ON schedule_deliveries(schedule_id)"
            )

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------
    # Task Queue
    # ------------------------------------------------------------------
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

    # ------------------------------------------------------------------
    # Conversation Memory
    # ------------------------------------------------------------------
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
        return [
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

    # ------------------------------------------------------------------
    # Alert Deduplication, Cooldown & Delivery Audit Log
    # ------------------------------------------------------------------
    def get_fingerprint(self, dedup_key: str) -> Optional[Dict[str, Any]]:
        row = self._conn.execute(
            "SELECT * FROM alert_fingerprints WHERE dedup_key = ?", (dedup_key,)
        ).fetchone()
        return dict(row) if row else None

    def upsert_fingerprint(
        self,
        dedup_key: str,
        rule_key: str,
        first_seen_at: float,
        last_seen_at: float,
        last_sent_at: Optional[float],
        hit_count: int,
        suppressed_count: int,
        escalated: bool,
    ) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO alert_fingerprints (
                    dedup_key, rule_key, first_seen_at, last_seen_at,
                    last_sent_at, hit_count, suppressed_count, escalated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(dedup_key) DO UPDATE SET
                    rule_key = excluded.rule_key,
                    first_seen_at = excluded.first_seen_at,
                    last_seen_at = excluded.last_seen_at,
                    last_sent_at = excluded.last_sent_at,
                    hit_count = excluded.hit_count,
                    suppressed_count = excluded.suppressed_count,
                    escalated = excluded.escalated
                """,
                (
                    dedup_key,
                    rule_key,
                    first_seen_at,
                    last_seen_at,
                    last_sent_at,
                    hit_count,
                    suppressed_count,
                    1 if escalated else 0,
                ),
            )

    def get_rule_last_sent(self, rule_key: str) -> Optional[float]:
        row = self._conn.execute(
            "SELECT last_sent_at FROM rule_cooldowns WHERE rule_key = ?", (rule_key,)
        ).fetchone()
        return float(row["last_sent_at"]) if row else None

    def set_rule_last_sent(self, rule_key: str, ts: float) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO rule_cooldowns (rule_key, last_sent_at)
                VALUES (?, ?)
                ON CONFLICT(rule_key) DO UPDATE SET last_sent_at = excluded.last_sent_at
                """,
                (rule_key, ts),
            )

    def record_alert_delivery(
        self,
        *,
        alert_id: str,
        source: str,
        severity: str,
        dedup_key: str,
        status: str,
        delivered_channel: Optional[str],
        attempted_channels: List[str],
        external_id: Optional[str],
        failover_used: bool,
        escalated: bool,
        reason: str = "",
        formatted_message: str = "",
        created_at: Optional[str] = None,
    ) -> int:
        ts = created_at or _utc_now()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO alert_deliveries (
                    alert_id, source, severity, dedup_key, status,
                    delivered_channel, attempted_channels_json, external_id,
                    failover_used, escalated, reason, formatted_message, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert_id,
                    source,
                    severity,
                    dedup_key,
                    status,
                    delivered_channel,
                    json.dumps(attempted_channels),
                    external_id,
                    1 if failover_used else 0,
                    1 if escalated else 0,
                    reason,
                    formatted_message,
                    ts,
                ),
            )
            return int(cur.lastrowid)

    def list_alert_deliveries(self, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM alert_deliveries ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [
            {
                "id": r["id"],
                "alert_id": r["alert_id"],
                "source": r["source"],
                "severity": r["severity"],
                "dedup_key": r["dedup_key"],
                "status": r["status"],
                "delivered_channel": r["delivered_channel"],
                "attempted_channels": json.loads(r["attempted_channels_json"]),
                "external_id": r["external_id"],
                "failover_used": bool(r["failover_used"]),
                "escalated": bool(r["escalated"]),
                "reason": r["reason"],
                "formatted_message": r["formatted_message"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Recurring Schedules & Idempotent Delivery Log
    # ------------------------------------------------------------------
    def _row_to_schedule(self, row: sqlite3.Row) -> ScheduleRecord:
        return ScheduleRecord(
            schedule_id=row["schedule_id"],
            name=row["name"],
            category=row["category"],
            recurrence=row["recurrence"],
            timezone_name=row["timezone_name"],
            time_of_day=row["time_of_day"],
            days_of_week=json.loads(row["days_of_week_json"]),
            interval_minutes=row["interval_minutes"],
            run_at=row["run_at"],
            reminder_offset_minutes=row["reminder_offset_minutes"],
            severity=row["severity"],
            template=row["template"],
            recipients=json.loads(row["recipients_json"]),
            payload=json.loads(row["payload_json"]),
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def create_schedule(
        self,
        *,
        name: str,
        category: str,
        recurrence: str,
        timezone_name: str = "Asia/Jakarta",
        time_of_day: Optional[str] = None,
        days_of_week: Optional[List[int]] = None,
        interval_minutes: Optional[int] = None,
        run_at: Optional[str] = None,
        reminder_offset_minutes: int = 0,
        severity: str = "info",
        template: str = "generic",
        recipients: Optional[Dict[str, str]] = None,
        payload: Optional[Dict[str, Any]] = None,
        enabled: bool = True,
        schedule_id: Optional[str] = None,
    ) -> ScheduleRecord:
        now = _utc_now()
        sid = schedule_id or f"sch_{uuid.uuid4().hex[:10]}"
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO schedules (
                    schedule_id, name, category, recurrence, timezone_name,
                    time_of_day, days_of_week_json, interval_minutes, run_at,
                    reminder_offset_minutes, severity, template,
                    recipients_json, payload_json, enabled, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    name,
                    category,
                    recurrence,
                    timezone_name,
                    time_of_day,
                    json.dumps(days_of_week or []),
                    interval_minutes,
                    run_at,
                    int(reminder_offset_minutes),
                    severity,
                    template,
                    json.dumps(recipients or {}),
                    json.dumps(payload or {}),
                    1 if enabled else 0,
                    now,
                    now,
                ),
            )
        return self.get_schedule(sid)  # type: ignore[return-value]

    def get_schedule(self, schedule_id: str) -> Optional[ScheduleRecord]:
        row = self._conn.execute(
            "SELECT * FROM schedules WHERE schedule_id = ?", (schedule_id,)
        ).fetchone()
        return self._row_to_schedule(row) if row else None

    def list_schedules(self, enabled_only: bool = False) -> List[ScheduleRecord]:
        if enabled_only:
            rows = self._conn.execute(
                "SELECT * FROM schedules WHERE enabled = 1 ORDER BY created_at ASC"
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM schedules ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_schedule(r) for r in rows]

    def has_schedule_delivery(self, occurrence_key: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM schedule_deliveries WHERE occurrence_key = ?", (occurrence_key,)
        ).fetchone()
        return row is not None

    def record_schedule_delivery(
        self,
        *,
        schedule_id: str,
        occurrence_key: str,
        status: str,
        delivered_channel: Optional[str],
        external_id: Optional[str],
        dispatched_at: Optional[str] = None,
    ) -> bool:
        """Atomically record a schedule occurrence delivery.

        Returns True if newly recorded, False if occurrence_key already existed (idempotent).
        """
        ts = dispatched_at or _utc_now()
        try:
            with self._conn:
                self._conn.execute(
                    """
                    INSERT INTO schedule_deliveries (
                        schedule_id, occurrence_key, status,
                        delivered_channel, external_id, dispatched_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (schedule_id, occurrence_key, status, delivered_channel, external_id, ts),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    def list_schedule_deliveries(
        self, schedule_id: Optional[str] = None, limit: int = 100
    ) -> List[Dict[str, Any]]:
        if schedule_id:
            rows = self._conn.execute(
                """
                SELECT * FROM schedule_deliveries
                WHERE schedule_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (schedule_id, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM schedule_deliveries ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]
