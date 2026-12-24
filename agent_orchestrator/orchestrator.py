"""Core AI Agent Orchestrator coordinating SQLite queue, memory, alert router, and schedules."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .connectors import (
    BaseConnector,
    CalendarConnector,
    EmailConnector,
    TelegramConnector,
    WhatsAppConnector,
)
from .guard import AlertGuard
from .router import AlertRouter, RoutingPolicy
from .scheduler import ScheduleOrchestrator
from .store import SQLiteOrchestratorStore, TaskRecord


class AgentOrchestrator:
    """Orchestrates multi-channel agent actions, alert routing, and recurring WIB schedules."""

    def __init__(
        self,
        store: Optional[SQLiteOrchestratorStore] = None,
        connectors: Optional[Dict[str, BaseConnector]] = None,
        max_attempts: int = 3,
        guard: Optional[AlertGuard] = None,
        policy: Optional[RoutingPolicy] = None,
        default_timezone: str = "Asia/Jakarta",
    ) -> None:
        self.store = store or SQLiteOrchestratorStore(":memory:")
        self.connectors: Dict[str, BaseConnector] = connectors or {
            "whatsapp": WhatsAppConnector(dry_run=True),
            "telegram": TelegramConnector(dry_run=True),
            "email": EmailConnector(dry_run=True),
            "calendar": CalendarConnector(dry_run=True),
        }
        self.max_attempts = max_attempts
        self.guard = guard or AlertGuard(self.store)
        self.router = AlertRouter(
            store=self.store,
            connectors=self.connectors,
            guard=self.guard,
            policy=policy,
        )
        self.scheduler = ScheduleOrchestrator(
            store=self.store,
            router=self.router,
            default_timezone=default_timezone,
        )

    def register_connector(self, channel: str, connector: BaseConnector) -> None:
        self.connectors[channel] = connector
        self.router.register_connector(channel, connector)

    def schedule_task(
        self,
        channel: str,
        recipient: str,
        action: str,
        payload: Dict[str, Any],
        scheduled_for: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> TaskRecord:
        if channel not in self.connectors:
            raise ValueError(f"Unsupported channel: {channel}")
        task = self.store.enqueue_task(
            channel=channel,
            recipient=recipient,
            action=action,
            payload=payload,
            scheduled_for=scheduled_for,
        )
        if session_id:
            self.store.append_memory(
                session_id=session_id,
                role="assistant",
                content=f"Scheduled {channel}:{action} for {recipient} (task {task.task_id}).",
                metadata={"task_id": task.task_id, "channel": channel},
            )
        return task

    def handle_incoming_message(
        self,
        session_id: str,
        sender: str,
        message: str,
    ) -> Dict[str, Any]:
        """Lightweight intent router that logs memory and enqueues follow-up tasks."""
        self.store.append_memory(session_id, "user", message, {"sender": sender})
        lower = message.lower()
        created_tasks: List[str] = []

        if any(kw in lower for kw in ("meeting", "jadwal", "calendar", "schedule")):
            task = self.schedule_task(
                channel="calendar",
                recipient=sender,
                action="create_event",
                payload={"title": f"Follow-up: {message[:40]}", "start_time": "2026-12-07T09:00:00Z"},
                session_id=session_id,
            )
            created_tasks.append(task.task_id)
        elif any(kw in lower for kw in ("email", "invoice", "kirim email")):
            task = self.schedule_task(
                channel="email",
                recipient=sender if "@" in sender else "ops@example.com",
                action="send_email",
                payload={"subject": "Agent Follow-Up", "body": message},
                session_id=session_id,
            )
            created_tasks.append(task.task_id)
        else:
            task = self.schedule_task(
                channel="whatsapp",
                recipient=sender if sender.startswith("+") else "+628110000000",
                action="send_reply",
                payload={"text": f"Acknowledged: {message}"},
                session_id=session_id,
            )
            created_tasks.append(task.task_id)

        return {
            "session_id": session_id,
            "created_tasks": created_tasks,
            "memory_length": len(self.store.get_memory(session_id)),
        }

    def run_due_tasks(self, as_of: Optional[str] = None, limit: int = 20) -> Dict[str, int]:
        due = self.store.fetch_due_tasks(as_of=as_of, limit=limit)
        completed = 0
        failed = 0
        for task in due:
            connector = self.connectors.get(task.channel)
            if not connector:
                self.store.mark_failed(
                    task.task_id,
                    f"No connector registered for channel '{task.channel}'",
                    max_attempts=self.max_attempts,
                )
                failed += 1
                continue
            res = connector.execute(task.recipient, task.action, task.payload)
            if res.ok:
                self.store.mark_completed(
                    task.task_id,
                    {"external_id": res.external_id, "detail": res.detail},
                )
                completed += 1
            else:
                self.store.mark_failed(task.task_id, res.error, max_attempts=self.max_attempts)
                failed += 1
        return {"processed": len(due), "completed": completed, "failed": failed}
