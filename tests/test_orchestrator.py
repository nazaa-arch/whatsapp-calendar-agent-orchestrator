"""Unit tests for WhatsApp & Calendar AI Agent Orchestrator."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from agent_orchestrator.cli import main as cli_main
from agent_orchestrator.orchestrator import AgentOrchestrator
from agent_orchestrator.store import SQLiteOrchestratorStore


class TestAgentOrchestrator(unittest.TestCase):
    def setUp(self) -> None:
        self.store = SQLiteOrchestratorStore(":memory:")
        self.orch = AgentOrchestrator(store=self.store, max_attempts=2)

    def tearDown(self) -> None:
        self.store.close()

    def test_schedule_and_run_whatsapp_task(self) -> None:
        task = self.orch.schedule_task(
            channel="whatsapp",
            recipient="+6281234567890",
            action="send_reminder",
            payload={"text": "Reminder: Sprint review at 10:00 WIB"},
            session_id="sess_1",
        )
        self.assertEqual(task.status, "pending")
        summary = self.orch.run_due_tasks()
        self.assertEqual(summary, {"processed": 1, "completed": 1, "failed": 0})
        updated = self.store.get_task(task.task_id)
        self.assertIsNotNone(updated)
        self.assertEqual(updated.status, "completed")
        self.assertIn("external_id", updated.result)

    def test_schedule_and_run_email_and_calendar(self) -> None:
        t_email = self.orch.schedule_task(
            channel="email",
            recipient="client@company.id",
            action="send_invite",
            payload={"subject": "Meeting Confirmation", "body": "Confirmed for tomorrow."},
        )
        t_cal = self.orch.schedule_task(
            channel="calendar",
            recipient="client@company.id",
            action="create_event",
            payload={"title": "Product Demo", "start_time": "2026-12-10T09:00:00Z", "duration_minutes": 45},
        )
        summary = self.orch.run_due_tasks()
        self.assertEqual(summary["completed"], 2)
        self.assertEqual(self.store.get_task(t_email.task_id).status, "completed")
        self.assertEqual(self.store.get_task(t_cal.task_id).status, "completed")

    def test_retry_and_permanent_failure(self) -> None:
        task = self.orch.schedule_task(
            channel="whatsapp",
            recipient="08123456789",  # Missing '+' E.164 prefix
            action="send_text",
            payload={"text": "Hello"},
        )
        # Attempt 1 fails, stays pending
        res1 = self.orch.run_due_tasks()
        self.assertEqual(res1["failed"], 1)
        t1 = self.store.get_task(task.task_id)
        self.assertEqual(t1.status, "pending")
        self.assertEqual(t1.attempts, 1)

        # Attempt 2 hits max_attempts=2, becomes failed
        res2 = self.orch.run_due_tasks()
        self.assertEqual(res2["failed"], 1)
        t2 = self.store.get_task(task.task_id)
        self.assertEqual(t2.status, "failed")
        self.assertEqual(t2.attempts, 2)

    def test_future_scheduled_task_not_processed_early(self) -> None:
        task = self.orch.schedule_task(
            channel="whatsapp",
            recipient="+6281234567890",
            action="send_text",
            payload={"text": "Future ping"},
            scheduled_for="2099-01-01T00:00:00+00:00",
        )
        summary = self.orch.run_due_tasks(as_of="2026-12-06T00:00:00+00:00")
        self.assertEqual(summary["processed"], 0)
        self.assertEqual(self.store.get_task(task.task_id).status, "pending")

    def test_incoming_message_routing_and_memory(self) -> None:
        res = self.orch.handle_incoming_message(
            session_id="wa_user_42",
            sender="founder@startup.id",
            message="Tolong jadwalkan meeting demo produk besok pagi",
        )
        self.assertEqual(len(res["created_tasks"]), 1)
        self.assertEqual(res["memory_length"], 2)
        mem = self.store.get_memory("wa_user_42")
        self.assertEqual(mem[0]["role"], "user")
        self.assertEqual(mem[1]["role"], "assistant")

    def test_unsupported_channel_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.orch.schedule_task("slack", "#general", "post", {"text": "hi"})

    def test_cli_workflow_with_sqlite_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_orch.db")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(
                    [
                        "--db",
                        db_path,
                        "schedule",
                        "--channel",
                        "whatsapp",
                        "--recipient",
                        "+62811223344",
                        "--action",
                        "notify",
                        "--payload",
                        json.dumps({"text": "CLI test"}),
                        "--session",
                        "cli_sess",
                    ]
                )
            self.assertEqual(rc, 0)
            scheduled = json.loads(buf.getvalue())
            self.assertEqual(scheduled["status"], "pending")

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["--db", db_path, "run"])
            self.assertEqual(rc2, 0)
            self.assertEqual(json.loads(buf2.getvalue())["completed"], 1)


if __name__ == "__main__":
    unittest.main()
