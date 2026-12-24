"""Alert fatigue protection: sliding-window deduplication, per-rule cooldown, escalation & quiet hours."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from typing import Dict, Optional
from zoneinfo import ZoneInfo

from .store import SQLiteOrchestratorStore

SEVERITY_ORDER = ("info", "warning", "critical")


def escalate_severity(severity: str) -> str:
    """Promote severity one level upward (info -> warning -> critical)."""
    try:
        idx = SEVERITY_ORDER.index(severity.lower())
    except ValueError:
        return "critical"
    return SEVERITY_ORDER[min(idx + 1, len(SEVERITY_ORDER) - 1)]


@dataclass
class QuietHoursConfig:
    """Timezone-aware quiet hours configuration (supports midnight wrap-around)."""

    enabled: bool = False
    start_hour: int = 22
    start_minute: int = 0
    end_hour: int = 6
    end_minute: int = 0
    timezone_name: str = "Asia/Jakarta"
    allow_critical: bool = True

    def is_quiet(self, now: datetime) -> bool:
        if not self.enabled:
            return False
        tz = ZoneInfo(self.timezone_name)
        local_dt = now.astimezone(tz) if now.tzinfo else now.replace(tzinfo=timezone.utc).astimezone(tz)
        current = local_dt.time()
        start = time(self.start_hour, self.start_minute)
        end = time(self.end_hour, self.end_minute)

        if start == end:
            return False
        if start < end:
            return start <= current < end
        # Wraps past midnight (e.g. 22:00 -> 06:00)
        return current >= start or current < end


@dataclass
class GuardDecision:
    allow: bool
    status: str  # "allow" | "suppressed_dedup" | "suppressed_cooldown" | "suppressed_quiet_hours"
    effective_severity: str
    escalated: bool = False
    suppressed_count: int = 0
    reason: str = ""


class AlertGuard:
    """Evaluates dedup windows, per-rule cooldowns, escalation windows, and quiet hours."""

    def __init__(
        self,
        store: SQLiteOrchestratorStore,
        *,
        dedup_window_seconds: int = 60,
        default_cooldown_seconds: int = 0,
        rule_cooldowns: Optional[Dict[str, int]] = None,
        escalation_threshold: int = 5,
        escalation_window_seconds: int = 300,
        quiet_hours: Optional[QuietHoursConfig] = None,
    ) -> None:
        self.store = store
        self.dedup_window_seconds = dedup_window_seconds
        self.default_cooldown_seconds = default_cooldown_seconds
        self.rule_cooldowns: Dict[str, int] = dict(rule_cooldowns or {})
        self.escalation_threshold = escalation_threshold
        self.escalation_window_seconds = escalation_window_seconds
        self.quiet_hours = quiet_hours or QuietHoursConfig(enabled=False)

    def _cooldown_for_rule(self, rule_key: str) -> int:
        if rule_key in self.rule_cooldowns:
            return self.rule_cooldowns[rule_key]
        # Support prefix matching (e.g. rule_key="cctv.warehouse_a" matches "cctv")
        prefix = rule_key.split(".", 1)[0]
        if prefix in self.rule_cooldowns:
            return self.rule_cooldowns[prefix]
        return self.default_cooldown_seconds

    def evaluate(
        self,
        *,
        dedup_key: str,
        rule_key: str,
        severity: str,
        now: Optional[datetime] = None,
        bypass_guard: bool = False,
    ) -> GuardDecision:
        """Evaluate whether an alert should be delivered, suppressed, or escalated."""
        current_dt = now or datetime.now(timezone.utc)
        if current_dt.tzinfo is None:
            current_dt = current_dt.replace(tzinfo=timezone.utc)
        ts = current_dt.timestamp()
        sev = severity.lower()

        if bypass_guard:
            return GuardDecision(allow=True, status="allow", effective_severity=sev)

        fp = self.store.get_fingerprint(dedup_key)
        escalated = False
        effective_severity = sev

        if fp is not None:
            age_since_first = ts - float(fp["first_seen_at"])
            last_sent = fp["last_sent_at"]
            within_escalation_window = age_since_first <= self.escalation_window_seconds
            within_dedup = (
                last_sent is not None
                and self.dedup_window_seconds > 0
                and (ts - float(last_sent)) < self.dedup_window_seconds
            )

            hit_count = int(fp["hit_count"]) + 1 if within_escalation_window else 1
            first_seen = float(fp["first_seen_at"]) if within_escalation_window else ts
            already_escalated = bool(fp["escalated"]) if within_escalation_window else False
            suppressed_count = int(fp["suppressed_count"]) if within_escalation_window else 0

            # Check escalation trigger on repeated noisy alerts
            if (
                self.escalation_threshold > 1
                and within_escalation_window
                and not already_escalated
                and hit_count >= self.escalation_threshold
            ):
                escalated = True
                effective_severity = escalate_severity(sev)
                self.store.upsert_fingerprint(
                    dedup_key=dedup_key,
                    rule_key=rule_key,
                    first_seen_at=first_seen,
                    last_seen_at=ts,
                    last_sent_at=ts,
                    hit_count=hit_count,
                    suppressed_count=suppressed_count,
                    escalated=True,
                )
                self.store.set_rule_last_sent(rule_key, ts)
                return GuardDecision(
                    allow=True,
                    status="allow",
                    effective_severity=effective_severity,
                    escalated=True,
                    suppressed_count=suppressed_count,
                    reason=(
                        f"Escalated from {sev} to {effective_severity} after "
                        f"{hit_count} hits within {self.escalation_window_seconds}s"
                    ),
                )

            # Sliding-window deduplication suppression
            if within_dedup:
                suppressed_count += 1
                self.store.upsert_fingerprint(
                    dedup_key=dedup_key,
                    rule_key=rule_key,
                    first_seen_at=first_seen,
                    last_seen_at=ts,
                    last_sent_at=last_sent,
                    hit_count=hit_count,
                    suppressed_count=suppressed_count,
                    escalated=already_escalated,
                )
                return GuardDecision(
                    allow=False,
                    status="suppressed_dedup",
                    effective_severity=sev,
                    suppressed_count=suppressed_count,
                    reason=(
                        f"Duplicate alert suppressed within {self.dedup_window_seconds}s "
                        f"(hit #{hit_count})"
                    ),
                )
        else:
            first_seen = ts
            hit_count = 1
            suppressed_count = 0
            already_escalated = False

        # Per-rule rate-limit cooldown check
        cooldown_sec = self._cooldown_for_rule(rule_key)
        if cooldown_sec > 0:
            rule_last_sent = self.store.get_rule_last_sent(rule_key)
            if rule_last_sent is not None and (ts - rule_last_sent) < cooldown_sec:
                remaining = int(cooldown_sec - (ts - rule_last_sent))
                self.store.upsert_fingerprint(
                    dedup_key=dedup_key,
                    rule_key=rule_key,
                    first_seen_at=first_seen,
                    last_seen_at=ts,
                    last_sent_at=fp["last_sent_at"] if fp else None,
                    hit_count=hit_count,
                    suppressed_count=suppressed_count + 1,
                    escalated=already_escalated,
                )
                return GuardDecision(
                    allow=False,
                    status="suppressed_cooldown",
                    effective_severity=sev,
                    suppressed_count=suppressed_count + 1,
                    reason=f"Rule '{rule_key}' in cooldown ({remaining}s remaining)",
                )

        # Quiet hours check (critical alerts can bypass when allow_critical=True)
        if self.quiet_hours.is_quiet(current_dt):
            if not (self.quiet_hours.allow_critical and effective_severity == "critical"):
                self.store.upsert_fingerprint(
                    dedup_key=dedup_key,
                    rule_key=rule_key,
                    first_seen_at=first_seen,
                    last_seen_at=ts,
                    last_sent_at=fp["last_sent_at"] if fp else None,
                    hit_count=hit_count,
                    suppressed_count=suppressed_count + 1,
                    escalated=already_escalated,
                )
                return GuardDecision(
                    allow=False,
                    status="suppressed_quiet_hours",
                    effective_severity=sev,
                    suppressed_count=suppressed_count + 1,
                    reason=(
                        f"Suppressed during quiet hours "
                        f"({self.quiet_hours.start_hour:02d}:{self.quiet_hours.start_minute:02d}-"
                        f"{self.quiet_hours.end_hour:02d}:{self.quiet_hours.end_minute:02d} "
                        f"{self.quiet_hours.timezone_name})"
                    ),
                )

        # Allowed -> record send timestamps
        self.store.upsert_fingerprint(
            dedup_key=dedup_key,
            rule_key=rule_key,
            first_seen_at=first_seen,
            last_seen_at=ts,
            last_sent_at=ts,
            hit_count=hit_count,
            suppressed_count=suppressed_count,
            escalated=already_escalated,
        )
        self.store.set_rule_last_sent(rule_key, ts)
        return GuardDecision(
            allow=True,
            status="allow",
            effective_severity=effective_severity,
            escalated=escalated,
            suppressed_count=suppressed_count,
        )
