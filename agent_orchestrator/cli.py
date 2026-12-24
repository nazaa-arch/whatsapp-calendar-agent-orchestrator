"""CLI entry point for WhatsApp & Calendar AI Agent Orchestrator."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from typing import Dict, List, Optional

from .orchestrator import AgentOrchestrator
from .router import AlertEnvelope
from .store import SQLiteOrchestratorStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-orchestrator",
        description="Multi-Channel Alert Router & WIB Schedule Orchestrator CLI",
    )
    parser.add_argument("--db", default="orchestrator.db", help="Path to SQLite database file")
    sub = parser.add_subparsers(dest="command", required=True)

    # Legacy / task queue commands
    sched = sub.add_parser("schedule", help="Schedule a channel task")
    sched.add_argument(
        "--channel", required=True, choices=["whatsapp", "telegram", "email", "calendar"]
    )
    sched.add_argument("--recipient", required=True)
    sched.add_argument("--action", required=True)
    sched.add_argument("--payload", required=True, help="JSON payload string")
    sched.add_argument("--session", default=None)

    sub.add_parser("run", help="Process all due tasks in queue")

    lst = sub.add_parser("list", help="List tasks in queue")
    lst.add_argument("--status", default=None, choices=["pending", "completed", "failed"])

    mem = sub.add_parser("memory", help="Inspect conversation memory for a session")
    mem.add_argument("--session", required=True)

    # Alert router command
    alert = sub.add_parser("dispatch-alert", help="Dispatch a multi-channel alert with dedup/failover")
    alert.add_argument("--source", required=True, help="Alert source/rule (e.g. cctv.warehouse_a)")
    alert.add_argument("--title", required=True)
    alert.add_argument("--body", required=True)
    alert.add_argument("--severity", default="info", choices=["info", "warning", "critical"])
    alert.add_argument("--template", default="generic")
    alert.add_argument("--whatsapp", default=None, help="WhatsApp E.164 recipient")
    alert.add_argument("--telegram", default=None, help="Telegram chat_id or @channel")
    alert.add_argument("--email", default=None, help="Email recipient")
    alert.add_argument("--dedup-key", default=None)
    alert.add_argument("--metadata", default="{}", help="JSON metadata object")

    # Recurring schedule commands
    add_sch = sub.add_parser("add-schedule", help="Register a timezone-aware recurring schedule")
    add_sch.add_argument("--name", required=True)
    add_sch.add_argument("--category", required=True, help="e.g. livestream, shift, attendance_digest")
    add_sch.add_argument(
        "--recurrence", required=True, choices=["once", "daily", "weekly", "interval"]
    )
    add_sch.add_argument("--timezone", default="Asia/Jakarta")
    add_sch.add_argument("--time", dest="time_of_day", default=None, help="HH:MM in target timezone")
    add_sch.add_argument("--days", default=None, help="Comma-separated weekday ints (0=Mon..6=Sun)")
    add_sch.add_argument("--interval-minutes", type=int, default=None)
    add_sch.add_argument("--run-at", default=None, help="ISO-8601 timestamp for recurrence=once")
    add_sch.add_argument("--reminder-offset", type=int, default=0, help="Minutes before event")
    add_sch.add_argument("--severity", default="info", choices=["info", "warning", "critical"])
    add_sch.add_argument("--template", default="generic")
    add_sch.add_argument("--whatsapp", default=None)
    add_sch.add_argument("--telegram", default=None)
    add_sch.add_argument("--payload", default="{}", help="JSON payload object")

    sub.add_parser("list-schedules", help="List registered recurring schedules")

    run_sch = sub.add_parser("run-schedules", help="Idempotently dispatch all due schedules")
    run_sch.add_argument("--as-of", default=None, help="Optional ISO-8601 timestamp override")

    # FastAPI server command
    srv = sub.add_parser("serve", help="Start the FastAPI HTTP server")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)

    return parser


def _build_recipients(
    whatsapp: Optional[str] = None,
    telegram: Optional[str] = None,
    email: Optional[str] = None,
) -> Dict[str, str]:
    recipients: Dict[str, str] = {}
    if whatsapp:
        recipients["whatsapp"] = whatsapp
    if telegram:
        recipients["telegram"] = telegram
    if email:
        recipients["email"] = email
    return recipients


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "serve":
        import uvicorn

        from .api import create_app

        app = create_app(db_path=args.db)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    store = SQLiteOrchestratorStore(args.db)
    orch = AgentOrchestrator(store=store)
    try:
        if args.command == "schedule":
            payload = json.loads(args.payload)
            task = orch.schedule_task(
                channel=args.channel,
                recipient=args.recipient,
                action=args.action,
                payload=payload,
                session_id=args.session,
            )
            print(json.dumps({"task_id": task.task_id, "status": task.status}, indent=2))
        elif args.command == "run":
            summary = orch.run_due_tasks()
            print(json.dumps(summary, indent=2))
        elif args.command == "list":
            tasks = orch.store.list_tasks(status=args.status)
            print(json.dumps([t.__dict__ for t in tasks], indent=2))
        elif args.command == "memory":
            entries = orch.store.get_memory(args.session)
            print(json.dumps(entries, indent=2))
        elif args.command == "dispatch-alert":
            envelope = AlertEnvelope(
                source=args.source,
                title=args.title,
                body=args.body,
                severity=args.severity,
                template=args.template,
                recipients=_build_recipients(args.whatsapp, args.telegram, args.email),
                dedup_key=args.dedup_key,
                metadata=json.loads(args.metadata),
            )
            result = orch.router.dispatch(envelope)
            print(json.dumps(result.to_dict(), indent=2))
        elif args.command == "add-schedule":
            days = (
                [int(d.strip()) for d in args.days.split(",") if d.strip()]
                if args.days
                else None
            )
            rec = orch.scheduler.add_schedule(
                name=args.name,
                category=args.category,
                recurrence=args.recurrence,
                recipients=_build_recipients(args.whatsapp, args.telegram),
                timezone_name=args.timezone,
                time_of_day=args.time_of_day,
                days_of_week=days,
                interval_minutes=args.interval_minutes,
                run_at=args.run_at,
                reminder_offset_minutes=args.reminder_offset,
                severity=args.severity,
                template=args.template,
                payload=json.loads(args.payload),
            )
            print(json.dumps(rec.__dict__, indent=2))
        elif args.command == "list-schedules":
            schedules = [s.__dict__ for s in orch.store.list_schedules()]
            print(json.dumps(schedules, indent=2))
        elif args.command == "run-schedules":
            as_of = datetime.fromisoformat(args.as_of) if args.as_of else None
            summary = orch.scheduler.run_due_schedules(as_of=as_of)
            print(json.dumps(summary.to_dict(), indent=2))
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
