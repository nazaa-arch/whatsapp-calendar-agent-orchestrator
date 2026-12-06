"""Pluggable mock/production connectors for WhatsApp, Email, and Calendar."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List


@dataclass
class ConnectorResult:
    ok: bool
    channel: str
    external_id: str
    detail: Dict[str, Any] = field(default_factory=dict)
    error: str = ""


class BaseConnector:
    channel: str = "base"

    def __init__(self) -> None:
        self.sent_log: List[Dict[str, Any]] = []

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        raise NotImplementedError


class WhatsAppConnector(BaseConnector):
    channel = "whatsapp"

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        if not recipient.startswith("+"):
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="WhatsApp recipient must be in E.164 format (e.g. +628123456789).",
            )
        msg_id = f"wamid.{uuid.uuid4().hex[:12]}"
        record = {
            "id": msg_id,
            "to": recipient,
            "action": action,
            "text": payload.get("text", ""),
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        self.sent_log.append(record)
        return ConnectorResult(ok=True, channel=self.channel, external_id=msg_id, detail=record)


class EmailConnector(BaseConnector):
    channel = "email"

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        if "@" not in recipient:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="Email recipient must be a valid email address.",
            )
        msg_id = f"mail_{uuid.uuid4().hex[:12]}"
        record = {
            "id": msg_id,
            "to": recipient,
            "action": action,
            "subject": payload.get("subject", "(No Subject)"),
            "body": payload.get("body", ""),
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        self.sent_log.append(record)
        return ConnectorResult(ok=True, channel=self.channel, external_id=msg_id, detail=record)


class CalendarConnector(BaseConnector):
    channel = "calendar"

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        title = payload.get("title")
        start_time = payload.get("start_time")
        if not title or not start_time:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="Calendar event requires 'title' and 'start_time' in payload.",
            )
        event_id = f"cal_{uuid.uuid4().hex[:12]}"
        record = {
            "id": event_id,
            "attendee": recipient,
            "action": action,
            "title": title,
            "start_time": start_time,
            "duration_minutes": int(payload.get("duration_minutes", 30)),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.sent_log.append(record)
        return ConnectorResult(ok=True, channel=self.channel, external_id=event_id, detail=record)
