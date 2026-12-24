"""Timezone-aware (Asia/Jakarta WIB) recurring schedule orchestrator with SQLite idempotency."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .router import AlertEnvelope, AlertRouter
from .store import ScheduleRecord, SQLiteOrchestratorStore

VALID_RECURRENCES = ("once", "daily", "weekly", "interval")


def _parse_hhmm(value: str) -> tuple[int, int]:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time_of_day '{value}'. Expected HH:MM (24-hour).")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"time_of_day out of range: '{value}'.")
    return hour, minute


@dataclass
class ScheduleRunSummary:
    evaluated: int
    dispatched: int
    skipped_idempotent: int
    failed: int
    deliveries: List[Dict[str, Any]]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "evaluated": self.evaluated,
            "dispatched": self.dispatched,
            "skipped_idempotent": self.skipped_idempotent,
            "failed": self.failed,
            "deliveries": self.deliveries,
        }


class ScheduleOrchestrator:
    """Manages live-stream schedules, shift reminders, and daily digests in WIB (or any IANA TZ)."""

    def __init__(
        self,
        store: SQLiteOrchestratorStore,
        router: AlertRouter,
        *,
        default_timezone: str = "Asia/Jakarta",
        grace_window_minutes: int = 10,
    ) -> None:
        self.store = store
        self.router = router
        self.default_timezone = default_timezone
        self.grace_window_minutes = grace_window_minutes

    def add_schedule(
        self,
        *,
        name: str,
        category: str,
        recurrence: str,
        recipients: Dict[str, str],
        timezone_name: Optional[str] = None,
        time_of_day: Optional[str] = None,
        days_of_week: Optional[List[int]] = None,
        interval_minutes: Optional[int] = None,
        run_at: Optional[str] = None,
        reminder_offset_minutes: int = 0,
        severity: str = "info",
        template: str = "generic",
        payload: Optional[Dict[str, Any]] = None,
        enabled: bool = True,
    ) -> ScheduleRecord:
        if recurrence not in VALID_RECURRENCES:
            raise ValueError(f"Unsupported recurrence '{recurrence}'. Use {VALID_RECURRENCES}.")

        tz_name = timezone_name or self.default_timezone
        # Validate timezone name early
        ZoneInfo(tz_name)

        if recurrence in ("daily", "weekly"):
            if not time_of_day:
                raise ValueError(f"recurrence='{recurrence}' requires time_of_day (HH:MM).")
            _parse_hhmm(time_of_day)
        if recurrence == "weekly":
            if not days_of_week:
                raise ValueError("recurrence='weekly' requires days_of_week (0=Mon..6=Sun).")
            if any(d < 0 or d > 6 for d in days_of_week):
                raise ValueError("days_of_week values must be between 0 (Mon) and 6 (Sun).")
        if recurrence == "interval":
            if not interval_minutes or interval_minutes <= 0:
                raise ValueError("recurrence='interval' requires positive interval_minutes.")
        if recurrence == "once" and not run_at:
            raise ValueError("recurrence='once' requires an ISO-8601 run_at timestamp.")

        return self.store.create_schedule(
            name=name,
            category=category,
            recurrence=recurrence,
            timezone_name=tz_name,
            time_of_day=time_of_day,
            days_of_week=days_of_week,
            interval_minutes=interval_minutes,
            run_at=run_at,
            reminder_offset_minutes=reminder_offset_minutes,
            severity=severity,
            template=template,
            recipients=recipients,
            payload=payload,
            enabled=enabled,
        )

    def _due_occurrence(self, sched: ScheduleRecord, now_utc: datetime) -> Optional[datetime]:
        """Return the due event occurrence datetime (in schedule's local TZ) if within dispatch window."""
        tz = ZoneInfo(sched.timezone_name)
        local_now = now_utc.astimezone(tz)
        offset = timedelta(minutes=sched.reminder_offset_minutes)
        grace = timedelta(minutes=self.grace_window_minutes)

        if sched.recurrence == "once":
            assert sched.run_at is not None
            event_dt = datetime.fromisoformat(sched.run_at)
            if event_dt.tzinfo is None:
                event_dt = event_dt.replace(tzinfo=tz)
            else:
                event_dt = event_dt.astimezone(tz)
            trigger_dt = event_dt - offset
            if trigger_dt <= local_now <= trigger_dt + grace:
                return event_dt
            return None

        if sched.recurrence in ("daily", "weekly"):
            assert sched.time_of_day is not None
            hour, minute = _parse_hhmm(sched.time_of_day)
            # Check today and tomorrow (handles reminder_offset crossing midnight, e.g. 00:05 event reminded at 23:50)
            for day_delta in (0, 1):
                candidate_date = (local_now + timedelta(days=day_delta)).date()
                if sched.recurrence == "weekly" and candidate_date.weekday() not in sched.days_of_week:
                    continue
                event_dt = datetime(
                    candidate_date.year,
                    candidate_date.month,
                    candidate_date.day,
                    hour,
                    minute,
                    tzinfo=tz,
                )
                trigger_dt = event_dt - offset
                if trigger_dt <= local_now <= trigger_dt + grace:
                    return event_dt
            return None

        if sched.recurrence == "interval":
            assert sched.interval_minutes is not None
            interval_sec = sched.interval_minutes * 60
            epoch_bucket = int(now_utc.timestamp() // interval_sec) * interval_sec
            return datetime.fromtimestamp(epoch_bucket, tz=timezone.utc).astimezone(tz)

        return None

    def run_due_schedules(self, as_of: Optional[datetime] = None) -> ScheduleRunSummary:
        """Evaluate all enabled schedules and idempotently dispatch any due occurrences."""
        now_utc = as_of or datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        else:
            now_utc = now_utc.astimezone(timezone.utc)

        schedules = self.store.list_schedules(enabled_only=True)
        dispatched = 0
        skipped_idempotent = 0
        failed = 0
        deliveries: List[Dict[str, Any]] = []

        for sched in schedules:
            event_dt = self._due_occurrence(sched, now_utc)
            if event_dt is None:
                continue

            occurrence_key = f"{sched.schedule_id}:{event_dt.isoformat()}"
            if self.store.has_schedule_delivery(occurrence_key):
                skipped_idempotent += 1
                continue

            metadata = dict(sched.payload)
            metadata.setdefault("schedule_id", sched.schedule_id)
            metadata.setdefault("category", sched.category)
            metadata.setdefault("start_time_wib", event_dt.strftime("%Y-%m-%d %H:%M %Z"))
            metadata.setdefault("date_wib", event_dt.strftime("%Y-%m-%d"))
            metadata.setdefault("reminder_offset_minutes", sched.reminder_offset_minutes)

            body = str(
                sched.payload.get(
                    "body",
                    f"Scheduled {sched.category} '{sched.name}' at {event_dt.strftime('%H:%M %Z')}.",
                )
            )
            envelope = AlertEnvelope(
                source=f"schedule.{sched.category}",
                title=sched.name,
                body=body,
                severity=sched.severity,
                recipients=sched.recipients,
                dedup_key=occurrence_key,
                rule_key=f"schedule.{sched.schedule_id}",
                template=sched.template,
                metadata=metadata,
            )

            result = self.router.dispatch(envelope, now=now_utc, bypass_guard=True)
            if result.status == "delivered":
                recorded = self.store.record_schedule_delivery(
                    schedule_id=sched.schedule_id,
                    occurrence_key=occurrence_key,
                    status="delivered",
                    delivered_channel=result.delivered_channel,
                    external_id=result.external_id,
                    dispatched_at=now_utc.isoformat(),
                )
                if recorded:
                    dispatched += 1
                    deliveries.append(
                        {
                            "schedule_id": sched.schedule_id,
                            "name": sched.name,
                            "occurrence_key": occurrence_key,
                            "channel": result.delivered_channel,
                            "external_id": result.external_id,
                            "failover_used": result.failover_used,
                        }
                    )
                else:
                    skipped_idempotent += 1
            else:
                failed += 1

        return ScheduleRunSummary(
            evaluated=len(schedules),
            dispatched=dispatched,
            skipped_idempotent=skipped_idempotent,
            failed=failed,
            deliveries=deliveries,
        )
