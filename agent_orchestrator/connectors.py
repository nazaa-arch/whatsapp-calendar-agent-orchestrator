"""Pluggable connectors for WhatsApp, Telegram, Email, and Calendar."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

try:
    import httpx
except ImportError:  # pragma: no cover - optional fallback when httpx isn't installed
    httpx = None  # type: ignore[assignment]


@dataclass
class ConnectorResult:
    ok: bool
    channel: str
    external_id: str
    detail: Dict[str, Any] = field(default_factory=dict)
    error: str = ""


class BaseConnector:
    channel: str = "base"

    def __init__(self, *, dry_run: bool = True) -> None:
        self.dry_run = dry_run
        self.sent_log: List[Dict[str, Any]] = []

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        raise NotImplementedError


class WhatsAppConnector(BaseConnector):
    """WhatsApp Cloud API / Webhook connector with safe dry-run mode."""

    channel = "whatsapp"

    def __init__(
        self,
        *,
        dry_run: bool = True,
        access_token: Optional[str] = None,
        phone_number_id: Optional[str] = None,
        webhook_url: Optional[str] = None,
        api_version: str = "v21.0",
        timeout_seconds: float = 10.0,
    ) -> None:
        super().__init__(dry_run=dry_run)
        self.access_token = access_token
        self.phone_number_id = phone_number_id
        self.webhook_url = webhook_url
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        if not recipient.startswith("+") or len(recipient) < 8:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="WhatsApp recipient must be in E.164 format (e.g. +628123456789).",
            )

        text = str(payload.get("text", ""))
        if not self.dry_run:
            return self._send_live(recipient, action, text, payload)

        msg_id = f"wamid.{uuid.uuid4().hex[:12]}"
        record = {
            "id": msg_id,
            "to": recipient,
            "action": action,
            "text": text,
            "dry_run": True,
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        self.sent_log.append(record)
        return ConnectorResult(ok=True, channel=self.channel, external_id=msg_id, detail=record)

    def _send_live(
        self,
        recipient: str,
        action: str,
        text: str,
        payload: Dict[str, Any],
    ) -> ConnectorResult:
        if httpx is None:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="httpx is required for live WhatsApp delivery.",
            )

        try:
            if self.webhook_url:
                resp = httpx.post(
                    self.webhook_url,
                    json={"to": recipient, "action": action, "text": text, "metadata": payload},
                    timeout=self.timeout_seconds,
                )
            elif self.access_token and self.phone_number_id:
                url = f"https://graph.facebook.com/{self.api_version}/{self.phone_number_id}/messages"
                headers = {"Authorization": f"Bearer {self.access_token}"}
                body = {
                    "messaging_product": "whatsapp",
                    "to": recipient.lstrip("+"),
                    "type": "text",
                    "text": {"body": text},
                }
                resp = httpx.post(url, headers=headers, json=body, timeout=self.timeout_seconds)
            else:
                return ConnectorResult(
                    ok=False,
                    channel=self.channel,
                    external_id="",
                    error="Live WhatsApp delivery requires webhook_url or access_token + phone_number_id.",
                )

            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            msg_id = (
                data.get("messages", [{}])[0].get("id")
                if isinstance(data.get("messages"), list) and data.get("messages")
                else data.get("id", f"wamid.{uuid.uuid4().hex[:12]}")
            )
            record = {
                "id": msg_id,
                "to": recipient,
                "action": action,
                "text": text,
                "dry_run": False,
                "status_code": resp.status_code,
                "sent_at": datetime.now(timezone.utc).isoformat(),
            }
            self.sent_log.append(record)
            return ConnectorResult(ok=True, channel=self.channel, external_id=str(msg_id), detail=record)
        except Exception as exc:  # noqa: BLE001
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error=f"WhatsApp live delivery failed: {exc}",
            )


class TelegramConnector(BaseConnector):
    """Telegram Bot API connector with safe dry-run mode."""

    channel = "telegram"

    def __init__(
        self,
        *,
        dry_run: bool = True,
        bot_token: Optional[str] = None,
        parse_mode: str = "HTML",
        timeout_seconds: float = 10.0,
    ) -> None:
        super().__init__(dry_run=dry_run)
        self.bot_token = bot_token
        self.parse_mode = parse_mode
        self.timeout_seconds = timeout_seconds

    def execute(self, recipient: str, action: str, payload: Dict[str, Any]) -> ConnectorResult:
        chat_id = str(recipient).strip()
        if not chat_id:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="Telegram recipient (chat_id or @channel) must not be empty.",
            )

        text = str(payload.get("text", ""))
        parse_mode = str(payload.get("parse_mode", self.parse_mode))

        if not self.dry_run:
            return self._send_live(chat_id, action, text, parse_mode)

        msg_id = f"tg_{uuid.uuid4().hex[:12]}"
        record = {
            "id": msg_id,
            "chat_id": chat_id,
            "action": action,
            "text": text,
            "parse_mode": parse_mode,
            "dry_run": True,
            "sent_at": datetime.now(timezone.utc).isoformat(),
        }
        self.sent_log.append(record)
        return ConnectorResult(ok=True, channel=self.channel, external_id=msg_id, detail=record)

    def _send_live(
        self,
        chat_id: str,
        action: str,
        text: str,
        parse_mode: str,
    ) -> ConnectorResult:
        if httpx is None:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="httpx is required for live Telegram delivery.",
            )
        if not self.bot_token:
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error="Live Telegram delivery requires bot_token.",
            )
        try:
            url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
            resp = httpx.post(
                url,
                json={"chat_id": chat_id, "text": text, "parse_mode": parse_mode},
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()
            data = resp.json() if resp.content else {}
            result = data.get("result", {}) if isinstance(data, dict) else {}
            msg_id = f"tg_{result.get('message_id', uuid.uuid4().hex[:12])}"
            record = {
                "id": msg_id,
                "chat_id": chat_id,
                "action": action,
                "text": text,
                "parse_mode": parse_mode,
                "dry_run": False,
                "status_code": resp.status_code,
                "sent_at": datetime.now(timezone.utc).isoformat(),
            }
            self.sent_log.append(record)
            return ConnectorResult(ok=True, channel=self.channel, external_id=msg_id, detail=record)
        except Exception as exc:  # noqa: BLE001
            return ConnectorResult(
                ok=False,
                channel=self.channel,
                external_id="",
                error=f"Telegram live delivery failed: {exc}",
            )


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
            "dry_run": self.dry_run,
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
            "dry_run": self.dry_run,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.sent_log.append(record)
        return ConnectorResult(ok=True, channel=self.channel, external_id=event_id, detail=record)
