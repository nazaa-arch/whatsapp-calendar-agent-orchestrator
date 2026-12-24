"""Tests for multi-channel AlertRouter, templates, failover, dedup, cooldown, escalation, and quiet hours."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from agent_orchestrator.connectors import (
    BaseConnector,
    ConnectorResult,
    TelegramConnector,
    WhatsAppConnector,
)
from agent_orchestrator.guard import AlertGuard, QuietHoursConfig
from agent_orchestrator.router import AlertEnvelope, AlertRouter
from agent_orchestrator.store import SQLiteOrchestratorStore


class FailingConnector(BaseConnector):
    def __init__(self, channel: str, error: str = "Upstream 503") -> None:
        super().__init__(dry_run=True)
        self.channel = channel
        self.error = error

    def execute(self, recipient: str, action: str, payload: dict) -> ConnectorResult:
        return ConnectorResult(ok=False, channel=self.channel, external_id="", error=self.error)


def test_severity_routing_and_templates() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    wa = WhatsAppConnector(dry_run=True)
    tg = TelegramConnector(dry_run=True)
    router = AlertRouter(store=store, connectors={"whatsapp": wa, "telegram": tg})

    recipients = {"whatsapp": "+6281234567890", "telegram": "-10099887766"}

    # Info defaults to Telegram primary
    info_res = router.dispatch(
        AlertEnvelope(
            source="hr.attendance_digest",
            title="Daily Attendance",
            body="All shifts covered.",
            severity="info",
            template="attendance_digest",
            recipients=recipients,
            metadata={"date_wib": "2026-12-24", "present": 18, "late": 1, "absent": 0},
        )
    )
    assert info_res.status == "delivered"
    assert info_res.delivered_channel == "telegram"
    assert info_res.failover_used is False
    assert "Present: 18 | Late: 1 | Absent: 0" in info_res.formatted_message

    # Warning defaults to WhatsApp primary
    warn_res = router.dispatch(
        AlertEnvelope(
            source="ads.roas_monitor",
            title="Promo Q4 ROAS Drop",
            body="Consider pausing adset B.",
            severity="warning",
            template="roas_anomaly",
            recipients=recipients,
            metadata={
                "campaign": "Promo Q4",
                "current_roas": 1.4,
                "threshold_roas": 2.5,
                "spend": "IDR 4,200,000",
            },
        )
    )
    assert warn_res.status == "delivered"
    assert warn_res.delivered_channel == "whatsapp"
    assert "Current ROAS: 1.4x (Threshold: 2.5x)" in warn_res.formatted_message
    store.close()


def test_whatsapp_to_telegram_automatic_failover() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    tg = TelegramConnector(dry_run=True)
    router = AlertRouter(
        store=store,
        connectors={
            "whatsapp": FailingConnector("whatsapp", "Meta Graph API timeout"),
            "telegram": tg,
        },
    )

    res = router.dispatch(
        AlertEnvelope(
            source="cctv.warehouse_a",
            title="Loading Bay Motion",
            body="Motion detected after hours.",
            severity="critical",
            template="cctv_motion",
            recipients={"whatsapp": "+6281234567890", "telegram": "-10011223344"},
            metadata={"camera": "CAM-04", "zone": "Dock 2", "confidence": "96%"},
        )
    )
    assert res.status == "delivered"
    assert res.delivered_channel == "telegram"
    assert res.attempted_channels == ["whatsapp", "telegram"]
    assert res.failover_used is True
    assert "whatsapp" in res.errors
    assert "CAM-04" in res.formatted_message
    assert len(tg.sent_log) == 1

    history = store.list_alert_deliveries(limit=5)
    assert len(history) == 1
    assert history[0]["failover_used"] is True
    assert history[0]["delivered_channel"] == "telegram"
    store.close()


def test_all_channels_fail_returns_failed_status() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    router = AlertRouter(
        store=store,
        connectors={
            "whatsapp": FailingConnector("whatsapp", "WA down"),
            "telegram": FailingConnector("telegram", "TG down"),
        },
    )
    res = router.dispatch(
        AlertEnvelope(
            source="sys.health",
            title="DB Down",
            body="Primary unreachable",
            severity="critical",
            recipients={"whatsapp": "+6281234567890", "telegram": "-10011223344"},
        )
    )
    assert res.status == "failed"
    assert res.delivered_channel is None
    assert res.attempted_channels == ["whatsapp", "telegram"]
    assert res.errors == {"whatsapp": "WA down", "telegram": "TG down"}
    store.close()


def test_sliding_window_dedup_and_escalation_for_cctv_bursts() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    guard = AlertGuard(
        store,
        dedup_window_seconds=60,
        escalation_threshold=4,
        escalation_window_seconds=300,
    )
    router = AlertRouter(store=store, guard=guard)
    recipients = {"whatsapp": "+6281234567890", "telegram": "-10011223344"}
    t0 = datetime(2026, 12, 24, 5, 0, 0, tzinfo=timezone.utc)

    # Hit 1 (t=0s): delivered as warning
    r1 = router.dispatch(
        AlertEnvelope(
            source="cctv.gate_1",
            title="Motion at Gate 1",
            body="Motion detected",
            severity="warning",
            dedup_key="cctv:gate_1:motion",
            recipients=recipients,
        ),
        now=t0,
    )
    assert r1.status == "delivered"
    assert r1.severity == "warning"

    # Hit 2 (t=5s) & Hit 3 (t=10s): suppressed by 60s dedup window
    r2 = router.dispatch(
        AlertEnvelope(
            source="cctv.gate_1",
            title="Motion at Gate 1",
            body="Motion detected",
            severity="warning",
            dedup_key="cctv:gate_1:motion",
            recipients=recipients,
        ),
        now=t0 + timedelta(seconds=5),
    )
    r3 = router.dispatch(
        AlertEnvelope(
            source="cctv.gate_1",
            title="Motion at Gate 1",
            body="Motion detected",
            severity="warning",
            dedup_key="cctv:gate_1:motion",
            recipients=recipients,
        ),
        now=t0 + timedelta(seconds=10),
    )
    assert r2.status == "suppressed_dedup"
    assert r3.status == "suppressed_dedup"

    # Hit 4 (t=15s): hits escalation_threshold=4 -> escalates warning -> critical & delivers!
    r4 = router.dispatch(
        AlertEnvelope(
            source="cctv.gate_1",
            title="Motion at Gate 1",
            body="Motion detected",
            severity="warning",
            dedup_key="cctv:gate_1:motion",
            recipients=recipients,
        ),
        now=t0 + timedelta(seconds=15),
    )
    assert r4.status == "delivered"
    assert r4.escalated is True
    assert r4.severity == "critical"
    assert "[ESCALATED]" in r4.formatted_message

    # After dedup window expires (t=90s): delivers normally again
    r5 = router.dispatch(
        AlertEnvelope(
            source="cctv.gate_1",
            title="Motion at Gate 1",
            body="Motion detected",
            severity="warning",
            dedup_key="cctv:gate_1:motion",
            recipients=recipients,
        ),
        now=t0 + timedelta(seconds=90),
    )
    assert r5.status == "delivered"
    store.close()


def test_per_rule_cooldown_stops_flapping_roas_alerts() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    guard = AlertGuard(
        store,
        dedup_window_seconds=30,
        rule_cooldowns={"roas": 300},
        escalation_threshold=10,
    )
    router = AlertRouter(store=store, guard=guard)
    recipients = {"whatsapp": "+6281234567890"}
    t0 = datetime(2026, 12, 24, 7, 0, 0, tzinfo=timezone.utc)

    first = router.dispatch(
        AlertEnvelope(
            source="roas.campaign_a",
            title="Campaign A ROAS Low",
            body="ROAS 1.3x",
            severity="warning",
            dedup_key="roas:camp_a",
            recipients=recipients,
        ),
        now=t0,
    )
    assert first.status == "delivered"

    # Different dedup_key, same rule prefix "roas" within 300s cooldown -> suppressed_cooldown
    flapping = router.dispatch(
        AlertEnvelope(
            source="roas.campaign_a",
            title="Campaign A ROAS Recovered Then Dropped",
            body="ROAS 1.2x",
            severity="warning",
            dedup_key="roas:camp_a:flap2",
            recipients=recipients,
        ),
        now=t0 + timedelta(seconds=120),
    )
    assert flapping.status == "suppressed_cooldown"

    # After 301s cooldown expires -> allowed
    after = router.dispatch(
        AlertEnvelope(
            source="roas.campaign_a",
            title="Campaign A ROAS Still Low",
            body="ROAS 1.1x",
            severity="warning",
            dedup_key="roas:camp_a:after",
            recipients=recipients,
        ),
        now=t0 + timedelta(seconds=301),
    )
    assert after.status == "delivered"
    store.close()


def test_quiet_hours_wib_suppresses_non_critical_and_allows_critical() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    guard = AlertGuard(
        store,
        quiet_hours=QuietHoursConfig(
            enabled=True,
            start_hour=22,
            start_minute=0,
            end_hour=6,
            end_minute=0,
            timezone_name="Asia/Jakarta",
            allow_critical=True,
        ),
    )
    router = AlertRouter(store=store, guard=guard)
    recipients = {"whatsapp": "+6281234567890", "telegram": "-10011223344"}
    wib = ZoneInfo("Asia/Jakarta")

    # 23:30 WIB (quiet hours) -> warning suppressed
    late_night = datetime(2026, 12, 24, 23, 30, tzinfo=wib)
    warn_res = router.dispatch(
        AlertEnvelope(
            source="ads.roas",
            title="Minor ROAS Dip",
            body="ROAS dipped slightly",
            severity="warning",
            recipients=recipients,
        ),
        now=late_night,
    )
    assert warn_res.status == "suppressed_quiet_hours"

    # 02:15 WIB (still quiet hours past midnight) -> critical breaks through!
    after_midnight = datetime(2026, 12, 25, 2, 15, tzinfo=wib)
    crit_res = router.dispatch(
        AlertEnvelope(
            source="cctv.vault",
            title="Intrusion Detected",
            body="Perimeter sensor triggered",
            severity="critical",
            recipients=recipients,
        ),
        now=after_midnight,
    )
    assert crit_res.status == "delivered"
    assert crit_res.severity == "critical"

    # 08:00 WIB (outside quiet hours) -> info delivered
    morning = datetime(2026, 12, 25, 8, 0, tzinfo=wib)
    info_res = router.dispatch(
        AlertEnvelope(
            source="ops.morning",
            title="Morning Brief",
            body="All systems nominal",
            severity="info",
            recipients=recipients,
        ),
        now=morning,
    )
    assert info_res.status == "delivered"
    store.close()


def test_invalid_severity_raises_value_error() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    router = AlertRouter(store=store)
    with pytest.raises(ValueError):
        router.dispatch(
            AlertEnvelope(
                source="test",
                title="Invalid",
                body="Bad severity",
                severity="urgent",
                recipients={"telegram": "-1001"},
            )
        )
    store.close()
