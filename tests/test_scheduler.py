"""Tests for timezone-aware (Asia/Jakarta WIB) ScheduleOrchestrator and SQLite idempotency."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

from agent_orchestrator.connectors import (
    BaseConnector,
    ConnectorResult,
    TelegramConnector,
    WhatsAppConnector,
)
from agent_orchestrator.router import AlertRouter
from agent_orchestrator.scheduler import ScheduleOrchestrator
from agent_orchestrator.store import SQLiteOrchestratorStore

WIB = ZoneInfo("Asia/Jakarta")


class AlwaysFailConnector(BaseConnector):
    def __init__(self, channel: str) -> None:
        super().__init__(dry_run=True)
        self.channel = channel

    def execute(self, recipient: str, action: str, payload: dict) -> ConnectorResult:
        return ConnectorResult(ok=False, channel=self.channel, external_id="", error="Forced outage")


def test_livestream_reminder_wib_offset_and_idempotency() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    wa = WhatsAppConnector(dry_run=True)
    tg = TelegramConnector(dry_run=True)
    router = AlertRouter(store=store, connectors={"whatsapp": wa, "telegram": tg})
    scheduler = ScheduleOrchestrator(store=store, router=router, grace_window_minutes=10)

    scheduler.add_schedule(
        name="Evening Flash Sale Live",
        category="livestream",
        recurrence="daily",
        timezone_name="Asia/Jakarta",
        time_of_day="19:00",
        reminder_offset_minutes=15,
        severity="warning",
        template="livestream_reminder",
        recipients={"whatsapp": "+6281234567890", "telegram": "-1005555"},
        payload={"host": "Host A", "platform": "TikTok Live", "body": "Check mic & lighting."},
    )

    # 18:30 WIB -> too early (reminder due at 18:45 WIB)
    early = scheduler.run_due_schedules(as_of=datetime(2026, 12, 24, 18, 30, tzinfo=WIB))
    assert early.dispatched == 0

    # 18:45 WIB -> due! Dispatched via WhatsApp
    due = scheduler.run_due_schedules(as_of=datetime(2026, 12, 24, 18, 45, tzinfo=WIB))
    assert due.dispatched == 1
    assert due.skipped_idempotent == 0
    assert len(wa.sent_log) == 1
    assert "Starts in 15 minutes." in wa.sent_log[0]["text"]
    assert "19:00 WIB" in wa.sent_log[0]["text"]

    # 18:47 WIB (2 minutes later, still inside grace window) -> idempotently skipped!
    repeat = scheduler.run_due_schedules(as_of=datetime(2026, 12, 24, 18, 47, tzinfo=WIB))
    assert repeat.dispatched == 0
    assert repeat.skipped_idempotent == 1
    assert len(wa.sent_log) == 1

    # Next day 18:46 WIB -> new occurrence_key -> dispatched again!
    next_day = scheduler.run_due_schedules(as_of=datetime(2026, 12, 25, 18, 46, tzinfo=WIB))
    assert next_day.dispatched == 1
    assert len(wa.sent_log) == 2
    store.close()


def test_weekly_shift_and_daily_attendance_digest_wib() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    tg = TelegramConnector(dry_run=True)
    wa = WhatsAppConnector(dry_run=True)
    router = AlertRouter(store=store, connectors={"whatsapp": wa, "telegram": tg})
    scheduler = ScheduleOrchestrator(store=store, router=router)

    # 2026-12-24 is Thursday (weekday=3)
    scheduler.add_schedule(
        name="Opening Crew Shift",
        category="shift",
        recurrence="weekly",
        timezone_name="Asia/Jakarta",
        time_of_day="08:00",
        days_of_week=[0, 2, 4],  # Mon, Wed, Fri
        severity="info",
        recipients={"telegram": "-100777"},
        payload={"body": "Opening checklist ready."},
    )
    scheduler.add_schedule(
        name="Daily Attendance Digest",
        category="attendance_digest",
        recurrence="daily",
        timezone_name="Asia/Jakarta",
        time_of_day="18:00",
        severity="info",
        template="attendance_digest",
        recipients={"telegram": "-100777"},
        payload={"present": 22, "late": 0, "absent": 1, "body": "1 planned leave."},
    )

    # Thursday 08:00 WIB -> shift should NOT fire
    thu_morning = scheduler.run_due_schedules(as_of=datetime(2026, 12, 24, 8, 0, tzinfo=WIB))
    assert thu_morning.dispatched == 0

    # Friday 08:02 WIB -> shift fires!
    fri_morning = scheduler.run_due_schedules(as_of=datetime(2026, 12, 25, 8, 2, tzinfo=WIB))
    assert fri_morning.dispatched == 1

    # Friday 18:01 WIB -> daily attendance digest fires!
    fri_evening = scheduler.run_due_schedules(as_of=datetime(2026, 12, 25, 18, 1, tzinfo=WIB))
    assert fri_evening.dispatched == 1
    assert "Present: 22 | Late: 0 | Absent: 1" in tg.sent_log[-1]["text"]
    store.close()


def test_sqlite_idempotency_persists_across_restart_and_failover() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "schedules.db")

        # Process 1: create schedule and dispatch with WhatsApp down -> Telegram failover
        store1 = SQLiteOrchestratorStore(db_path)
        tg1 = TelegramConnector(dry_run=True)
        router1 = AlertRouter(
            store=store1,
            connectors={"whatsapp": AlwaysFailConnector("whatsapp"), "telegram": tg1},
        )
        sched1 = ScheduleOrchestrator(store=store1, router=router1)
        sched1.add_schedule(
            name="One-Off Product Launch Live",
            category="livestream",
            recurrence="once",
            timezone_name="Asia/Jakarta",
            run_at="2026-12-24T20:00:00+07:00",
            reminder_offset_minutes=10,
            severity="critical",
            template="livestream_reminder",
            recipients={"whatsapp": "+6281234567890", "telegram": "-100888"},
        )
        run1 = sched1.run_due_schedules(as_of=datetime(2026, 12, 24, 19, 51, tzinfo=WIB))
        assert run1.dispatched == 1
        assert run1.deliveries[0]["channel"] == "telegram"
        assert run1.deliveries[0]["failover_used"] is True
        store1.close()

        # Process 2 (fresh restart against same SQLite DB): must skip already-delivered occurrence
        store2 = SQLiteOrchestratorStore(db_path)
        tg2 = TelegramConnector(dry_run=True)
        router2 = AlertRouter(
            store=store2,
            connectors={"whatsapp": WhatsAppConnector(dry_run=True), "telegram": tg2},
        )
        sched2 = ScheduleOrchestrator(store=store2, router=router2)
        run2 = sched2.run_due_schedules(as_of=datetime(2026, 12, 24, 19, 53, tzinfo=WIB))
        assert run2.dispatched == 0
        assert run2.skipped_idempotent == 1
        assert len(tg2.sent_log) == 0
        store2.close()
