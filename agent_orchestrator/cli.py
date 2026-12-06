"""CLI entry point for WhatsApp & Calendar AI Agent Orchestrator."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from .orchestrator import AgentOrchestrator
from .store import SQLiteOrchestratorStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-orchestrator",
        description="WhatsApp, Email & Calendar AI Agent Orchestrator CLI",
    )
    parser.add_argument("--db", default="orchestrator.db", help="Path to SQLite database file")
    sub = parser.add_subparsers(dest="command", required=True)

    sched = sub.add_parser("schedule", help="Schedule a channel task")
    sched.add_argument("--channel", required=True, choices=["whatsapp", "email", "calendar"])
    sched.add_argument("--recipient", required=True)
    sched.add_argument("--action", required=True)
    sched.add_argument("--payload", required=True, help="JSON payload string")
    sched.add_argument("--session", default=None)

    sub.add_parser("run", help="Process all due tasks in queue")

    lst = sub.add_parser("list", help="List tasks in queue")
    lst.add_argument("--status", default=None, choices=["pending", "completed", "failed"])

    mem = sub.add_parser("memory", help="Inspect conversation memory for a session")
    mem.add_argument("--session", required=True)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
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
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
