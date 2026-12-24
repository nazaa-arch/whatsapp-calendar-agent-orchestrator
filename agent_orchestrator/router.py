"""Multi-channel alert router with templates, severity routing, and automatic failover."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from .connectors import (
    BaseConnector,
    CalendarConnector,
    EmailConnector,
    TelegramConnector,
    WhatsAppConnector,
)
from .guard import AlertGuard
from .store import SQLiteOrchestratorStore

VALID_SEVERITIES = ("info", "warning", "critical")


@dataclass
class AlertEnvelope:
    """Unified multi-channel alert message envelope."""

    source: str
    title: str
    body: str
    severity: str = "info"
    recipients: Dict[str, str] = field(default_factory=dict)
    dedup_key: Optional[str] = None
    rule_key: Optional[str] = None
    template: str = "generic"
    metadata: Dict[str, Any] = field(default_factory=dict)
    alert_id: str = field(default_factory=lambda: f"alt_{uuid.uuid4().hex[:10]}")
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def resolved_dedup_key(self) -> str:
        return self.dedup_key or f"{self.source}:{self.title}"

    def resolved_rule_key(self) -> str:
        return self.rule_key or self.source


@dataclass
class RoutingPolicy:
    """Ordered channel routing policy per alert severity."""

    channels_by_severity: Dict[str, List[str]] = field(
        default_factory=lambda: {
            "info": ["telegram", "whatsapp"],
            "warning": ["whatsapp", "telegram"],
            "critical": ["whatsapp", "telegram"],
        }
    )

    def channels_for(self, severity: str) -> List[str]:
        sev = severity.lower()
        return list(self.channels_by_severity.get(sev, ["whatsapp", "telegram"]))


@dataclass
class DispatchResult:
    alert_id: str
    status: str  # delivered | suppressed_dedup | suppressed_cooldown | suppressed_quiet_hours | failed
    severity: str
    delivered_channel: Optional[str] = None
    attempted_channels: List[str] = field(default_factory=list)
    external_id: Optional[str] = None
    failover_used: bool = False
    escalated: bool = False
    suppressed_count: int = 0
    reason: str = ""
    formatted_message: str = ""
    errors: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "alert_id": self.alert_id,
            "status": self.status,
            "severity": self.severity,
            "delivered_channel": self.delivered_channel,
            "attempted_channels": self.attempted_channels,
            "external_id": self.external_id,
            "failover_used": self.failover_used,
            "escalated": self.escalated,
            "suppressed_count": self.suppressed_count,
            "reason": self.reason,
            "formatted_message": self.formatted_message,
            "errors": self.errors,
        }


TemplateRenderer = Callable[[AlertEnvelope, str, bool], str]


def _render_generic(env: AlertEnvelope, severity: str, escalated: bool) -> str:
    esc_tag = " [ESCALATED]" if escalated else ""
    lines = [
        f"[{severity.upper()}]{esc_tag} {env.title}",
        f"Source: {env.source}",
        env.body,
    ]
    return "\n".join(line for line in lines if line)


def _render_cctv_motion(env: AlertEnvelope, severity: str, escalated: bool) -> str:
    m = env.metadata
    esc_tag = " [ESCALATED]" if escalated else ""
    camera = m.get("camera", env.source)
    zone = m.get("zone", "General")
    confidence = m.get("confidence", "N/A")
    snapshot = m.get("snapshot_url")
    lines = [
        f"[{severity.upper()}]{esc_tag} CCTV Motion Alert: {env.title}",
        f"Camera: {camera} | Zone: {zone} | Confidence: {confidence}",
        env.body,
    ]
    if snapshot:
        lines.append(f"Snapshot: {snapshot}")
    return "\n".join(lines)


def _render_roas_anomaly(env: AlertEnvelope, severity: str, escalated: bool) -> str:
    m = env.metadata
    esc_tag = " [ESCALATED]" if escalated else ""
    campaign = m.get("campaign", env.title)
    roas = m.get("current_roas", "N/A")
    threshold = m.get("threshold_roas", "N/A")
    spend = m.get("spend", "N/A")
    lines = [
        f"[{severity.upper()}]{esc_tag} ROAS Anomaly: {campaign}",
        f"Current ROAS: {roas}x (Threshold: {threshold}x) | Spend: {spend}",
        env.body,
    ]
    return "\n".join(lines)


def _render_livestream_reminder(env: AlertEnvelope, severity: str, escalated: bool) -> str:
    m = env.metadata
    host = m.get("host", "TBD")
    platform = m.get("platform", "Live Channel")
    start_wib = m.get("start_time_wib", "TBD")
    lead_min = m.get("reminder_offset_minutes", 0)
    lines = [
        f"[{severity.upper()}] Live-Stream Reminder: {env.title}",
        f"Platform: {platform} | Host: {host} | Start: {start_wib}",
    ]
    if lead_min:
        lines.append(f"Starts in {lead_min} minutes.")
    if env.body:
        lines.append(env.body)
    return "\n".join(lines)


def _render_attendance_digest(env: AlertEnvelope, severity: str, escalated: bool) -> str:
    m = env.metadata
    date_label = m.get("date_wib", "Today")
    present = m.get("present", 0)
    late = m.get("late", 0)
    absent = m.get("absent", 0)
    lines = [
        f"[{severity.upper()}] Daily Attendance & Ops Digest ({date_label})",
        f"Present: {present} | Late: {late} | Absent: {absent}",
        env.body,
    ]
    return "\n".join(line for line in lines if line)


DEFAULT_TEMPLATES: Dict[str, TemplateRenderer] = {
    "generic": _render_generic,
    "cctv_motion": _render_cctv_motion,
    "roas_anomaly": _render_roas_anomaly,
    "livestream_reminder": _render_livestream_reminder,
    "attendance_digest": _render_attendance_digest,
}


class AlertRouter:
    """Routes alerts across WhatsApp/Telegram/Email with dedup, cooldown, quiet hours, and failover."""

    def __init__(
        self,
        store: SQLiteOrchestratorStore,
        *,
        connectors: Optional[Dict[str, BaseConnector]] = None,
        guard: Optional[AlertGuard] = None,
        policy: Optional[RoutingPolicy] = None,
        templates: Optional[Dict[str, TemplateRenderer]] = None,
        default_recipients: Optional[Dict[str, str]] = None,
    ) -> None:
        self.store = store
        self.connectors: Dict[str, BaseConnector] = connectors or {
            "whatsapp": WhatsAppConnector(dry_run=True),
            "telegram": TelegramConnector(dry_run=True),
            "email": EmailConnector(dry_run=True),
            "calendar": CalendarConnector(dry_run=True),
        }
        self.guard = guard or AlertGuard(store)
        self.policy = policy or RoutingPolicy()
        self.templates: Dict[str, TemplateRenderer] = {
            **DEFAULT_TEMPLATES,
            **(templates or {}),
        }
        self.default_recipients: Dict[str, str] = dict(default_recipients or {})

    def register_connector(self, channel: str, connector: BaseConnector) -> None:
        self.connectors[channel] = connector

    def format_message(
        self, envelope: AlertEnvelope, severity: str, escalated: bool = False
    ) -> str:
        renderer = self.templates.get(envelope.template, _render_generic)
        return renderer(envelope, severity, escalated)

    def dispatch(
        self,
        envelope: AlertEnvelope,
        *,
        now: Optional[datetime] = None,
        bypass_guard: bool = False,
    ) -> DispatchResult:
        sev = envelope.severity.lower()
        if sev not in VALID_SEVERITIES:
            raise ValueError(f"Unsupported severity '{envelope.severity}'. Use {VALID_SEVERITIES}.")

        dedup_key = envelope.resolved_dedup_key()
        rule_key = envelope.resolved_rule_key()
        decision = self.guard.evaluate(
            dedup_key=dedup_key,
            rule_key=rule_key,
            severity=sev,
            now=now,
            bypass_guard=bypass_guard,
        )

        effective_sev = decision.effective_severity
        formatted = self.format_message(envelope, effective_sev, decision.escalated)

        if not decision.allow:
            self.store.record_alert_delivery(
                alert_id=envelope.alert_id,
                source=envelope.source,
                severity=effective_sev,
                dedup_key=dedup_key,
                status=decision.status,
                delivered_channel=None,
                attempted_channels=[],
                external_id=None,
                failover_used=False,
                escalated=False,
                reason=decision.reason,
                formatted_message=formatted,
            )
            return DispatchResult(
                alert_id=envelope.alert_id,
                status=decision.status,
                severity=effective_sev,
                suppressed_count=decision.suppressed_count,
                reason=decision.reason,
                formatted_message=formatted,
            )

        merged_recipients = {**self.default_recipients, **envelope.recipients}
        ordered_channels = self.policy.channels_for(effective_sev)

        # Include any explicit recipient channel not in policy as final fallback
        for ch in merged_recipients:
            if ch not in ordered_channels:
                ordered_channels.append(ch)

        attempted: List[str] = []
        errors: Dict[str, str] = {}

        for idx, channel in enumerate(ordered_channels):
            recipient = merged_recipients.get(channel)
            connector = self.connectors.get(channel)
            if not recipient or not connector:
                continue

            attempted.append(channel)
            payload = (
                {"subject": envelope.title, "body": formatted}
                if channel == "email"
                else {"text": formatted, "metadata": envelope.metadata}
            )
            res = connector.execute(recipient=recipient, action="dispatch_alert", payload=payload)
            if res.ok:
                failover_used = len(attempted) > 1 or idx > 0 and len(errors) > 0
                self.store.record_alert_delivery(
                    alert_id=envelope.alert_id,
                    source=envelope.source,
                    severity=effective_sev,
                    dedup_key=dedup_key,
                    status="delivered",
                    delivered_channel=channel,
                    attempted_channels=attempted,
                    external_id=res.external_id,
                    failover_used=failover_used,
                    escalated=decision.escalated,
                    reason=decision.reason,
                    formatted_message=formatted,
                )
                return DispatchResult(
                    alert_id=envelope.alert_id,
                    status="delivered",
                    severity=effective_sev,
                    delivered_channel=channel,
                    attempted_channels=attempted,
                    external_id=res.external_id,
                    failover_used=failover_used,
                    escalated=decision.escalated,
                    suppressed_count=decision.suppressed_count,
                    reason=decision.reason,
                    formatted_message=formatted,
                    errors=errors,
                )
            errors[channel] = res.error or "Delivery failed"

        fail_reason = (
            "All candidate channels failed"
            if attempted
            else "No configured channel/recipient available for alert"
        )
        self.store.record_alert_delivery(
            alert_id=envelope.alert_id,
            source=envelope.source,
            severity=effective_sev,
            dedup_key=dedup_key,
            status="failed",
            delivered_channel=None,
            attempted_channels=attempted,
            external_id=None,
            failover_used=len(attempted) > 1,
            escalated=decision.escalated,
            reason=fail_reason,
            formatted_message=formatted,
        )
        return DispatchResult(
            alert_id=envelope.alert_id,
            status="failed",
            severity=effective_sev,
            attempted_channels=attempted,
            failover_used=len(attempted) > 1,
            escalated=decision.escalated,
            reason=fail_reason,
            formatted_message=formatted,
            errors=errors,
        )
