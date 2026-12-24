"""Tests for HMAC webhook verification, FastAPI endpoints, and extended CLI commands."""

from __future__ import annotations

import io
import json
import os
import tempfile
from contextlib import redirect_stdout

from fastapi.testclient import TestClient

from agent_orchestrator.api import create_app
from agent_orchestrator.cli import main as cli_main
from agent_orchestrator.orchestrator import AgentOrchestrator
from agent_orchestrator.security import sign_payload, verify_hmac_signature
from agent_orchestrator.store import SQLiteOrchestratorStore


def test_hmac_sign_and_verify() -> None:
    secret = "test_webhook_secret_123"
    payload = b'{"event":"motion","camera":"CAM-01"}'
    sig = sign_payload(secret, payload)

    assert sig.startswith("sha256=")
    assert verify_hmac_signature(secret, payload, sig) is True
    assert verify_hmac_signature(secret, payload + b" ", sig) is False
    assert verify_hmac_signature("wrong_secret", payload, sig) is False
    assert verify_hmac_signature(secret, payload, None) is False
    assert verify_hmac_signature(secret, payload, sig.replace("sha256=", "")) is False
    assert (
        verify_hmac_signature(
            secret, payload, sig.replace("sha256=", ""), require_prefix=False
        )
        is True
    )


def test_fastapi_health_alerts_schedules_and_webhooks() -> None:
    store = SQLiteOrchestratorStore(":memory:")
    orch = AgentOrchestrator(store=store)
    app = create_app(
        orchestrator=orch,
        webhook_secret="super_secret_key",
        verify_token="verify_me_123",
    )
    client = TestClient(app)

    # 1. Health endpoint
    health = client.get("/health")
    assert health.status_code == 200
    hdata = health.json()
    assert hdata["status"] == "ok"
    assert hdata["timezone"] == "Asia/Jakarta"
    assert "whatsapp" in hdata["channels"]
    assert "telegram" in hdata["channels"]

    # 2. Dispatch alert + dedup on second identical call
    alert_body = {
        "source": "cctv.storefront",
        "title": "Motion Front Door",
        "body": "Detected at 21:05 WIB",
        "severity": "warning",
        "template": "cctv_motion",
        "dedup_key": "cctv:front:1",
        "recipients": {"whatsapp": "+6281234567890", "telegram": "-100123"},
        "metadata": {"camera": "CAM-01", "zone": "Entrance", "confidence": "92%"},
        "as_of": "2026-12-24T14:05:00+00:00",
    }
    r1 = client.post("/v1/alerts/dispatch", json=alert_body)
    assert r1.status_code == 200
    assert r1.json()["status"] == "delivered"
    assert r1.json()["delivered_channel"] == "whatsapp"

    r2 = client.post("/v1/alerts/dispatch", json=alert_body)
    assert r2.status_code == 200
    assert r2.json()["status"] == "suppressed_dedup"

    hist = client.get("/v1/alerts/history")
    assert hist.status_code == 200
    assert hist.json()["count"] == 2

    # 3. Schedules CRUD + idempotent run
    sched_resp = client.post(
        "/v1/schedules",
        json={
            "name": "Daily Attendance Digest",
            "category": "attendance_digest",
            "recurrence": "daily",
            "timezone_name": "Asia/Jakarta",
            "time_of_day": "18:00",
            "severity": "info",
            "template": "attendance_digest",
            "recipients": {"telegram": "-100999"},
            "payload": {"present": 15, "late": 2, "absent": 0},
        },
    )
    assert sched_resp.status_code == 200
    assert sched_resp.json()["timezone_name"] == "Asia/Jakarta"

    listed = client.get("/v1/schedules")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    run1 = client.post("/v1/schedules/run", json={"as_of": "2026-12-24T18:01:00+07:00"})
    assert run1.status_code == 200
    assert run1.json()["dispatched"] == 1

    run2 = client.post("/v1/schedules/run", json={"as_of": "2026-12-24T18:03:00+07:00"})
    assert run2.status_code == 200
    assert run2.json()["dispatched"] == 0
    assert run2.json()["skipped_idempotent"] == 1

    # 4. WhatsApp Webhook GET challenge
    ok_challenge = client.get(
        "/v1/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "verify_me_123", "hub.challenge": "998877"},
    )
    assert ok_challenge.status_code == 200
    assert ok_challenge.text == "998877"

    bad_challenge = client.get(
        "/v1/webhooks/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "998877"},
    )
    assert bad_challenge.status_code == 403

    # 5. WhatsApp Webhook POST HMAC verification
    wa_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {"from": "6281234567890", "text": {"body": "Tolong jadwalkan meeting besok"}}
                            ]
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(wa_payload).encode("utf-8")

    # Missing signature -> 401
    unauth = client.post("/v1/webhooks/whatsapp", content=raw, headers={"Content-Type": "application/json"})
    assert unauth.status_code == 401

    # Invalid signature -> 401
    bad_sig = client.post(
        "/v1/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert bad_sig.status_code == 401

    # Valid signature -> 200 and enqueues calendar task
    valid_sig = sign_payload("super_secret_key", raw)
    ok_post = client.post(
        "/v1/webhooks/whatsapp",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": valid_sig},
    )
    assert ok_post.status_code == 200
    pdata = ok_post.json()
    assert pdata["verified"] is True
    assert pdata["messages_processed"] == 1
    assert len(pdata["routed"][0]["created_tasks"]) == 1
    store.close()


def test_cli_alert_and_schedule_commands() -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = os.path.join(tmpdir, "cli_expert.db")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(
                [
                    "--db",
                    db_path,
                    "dispatch-alert",
                    "--source",
                    "roas.monitor",
                    "--title",
                    "ROAS Drop",
                    "--body",
                    "Campaign X below 2.0x",
                    "--severity",
                    "warning",
                    "--template",
                    "roas_anomaly",
                    "--whatsapp",
                    "+6281234567890",
                    "--telegram",
                    "-100123",
                    "--metadata",
                    json.dumps({"campaign": "Campaign X", "current_roas": 1.6, "threshold_roas": 2.0}),
                ]
            )
        assert rc == 0
        out = json.loads(buf.getvalue())
        assert out["status"] == "delivered"
        assert out["delivered_channel"] == "whatsapp"

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            rc2 = cli_main(
                [
                    "--db",
                    db_path,
                    "add-schedule",
                    "--name",
                    "Nightly Live",
                    "--category",
                    "livestream",
                    "--recurrence",
                    "daily",
                    "--time",
                    "20:00",
                    "--reminder-offset",
                    "15",
                    "--telegram",
                    "-100123",
                ]
            )
        assert rc2 == 0
        assert json.loads(buf2.getvalue())["name"] == "Nightly Live"

        buf3 = io.StringIO()
        with redirect_stdout(buf3):
            rc3 = cli_main(
                ["--db", db_path, "run-schedules", "--as-of", "2026-12-24T19:46:00+07:00"]
            )
        assert rc3 == 0
        assert json.loads(buf3.getvalue())["dispatched"] == 1
