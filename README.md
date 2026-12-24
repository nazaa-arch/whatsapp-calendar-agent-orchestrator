# WhatsApp & Calendar AI Agent Orchestrator

[![CI](https://github.com/nazaa-arch/whatsapp-calendar-agent-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/nazaa-arch/whatsapp-calendar-agent-orchestrator/actions/workflows/ci.yml) ![Release](https://img.shields.io/badge/version-v1.0.0-blue) ![Update](https://img.shields.io/badge/label-update%20%7C%202026--12--24-2ea44f) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

Production-ready **multi-channel alert router**, **alert-fatigue guard**, and **timezone-aware (`Asia/Jakarta` WIB) schedule orchestrator** for **WhatsApp Cloud API**, **Telegram Bot API**, **Email**, and **Calendar**, backed by SQLite persistence and a FastAPI + CLI interface.

Built for operational automation workflows such as **CCTV motion alerts**, **ROAS anomaly monitoring**, **live-stream schedule reminders**, **crew shift alerts**, and **daily attendance/performance digests**.

## Key Features

- **Multi-Channel Alert Router (`agent_orchestrator/router.py`, `connectors.py`)**:
  - Unified `AlertEnvelope` with severity-based routing (`info` -> Telegram primary, `warning`/`critical` -> WhatsApp primary).
  - Automatic channel failover (e.g., **WhatsApp -> Telegram** on API timeout or delivery error) with dry-run/mock mode and live HTTP delivery support.
  - Built-in message templates: `cctv_motion`, `roas_anomaly`, `livestream_reminder`, `attendance_digest`, and `generic`.
- **Alert Deduplication, Cooldown, Escalation & Quiet Hours (`agent_orchestrator/guard.py`)**:
  - Sliding-window deduplication prevents 5-second CCTV motion bursts from spamming operators.
  - Per-rule rate-limit cooldowns (with prefix matching, e.g. `roas.*`) stop flapping ad-performance alerts.
  - Escalation window automatically promotes persistent repeated alerts (`warning` -> `critical`) and breaks through once.
  - Timezone-aware quiet hours (default `Asia/Jakarta` WIB, supports midnight wrap-around like `22:00-06:00`) suppress non-critical noise while letting `critical` alerts through.
- **Timezone-Aware Schedule Orchestrator (`agent_orchestrator/scheduler.py`)**:
  - Supports `once`, `daily`, `weekly`, and `interval` schedules in `Asia/Jakarta` (WIB) or any IANA timezone.
  - Supports pre-event `reminder_offset_minutes` (e.g., 15-minute heads-up before a 19:00 WIB live stream).
  - **SQLite Idempotent Delivery Log** (`schedule_deliveries` with `UNIQUE(occurrence_key)`) guarantees no duplicate reminders or daily digests across retries or process restarts.
- **HMAC Webhook Verification & FastAPI / CLI (`agent_orchestrator/security.py`, `api.py`, `cli.py`)**:
  - Constant-time HMAC-SHA256 verification (`X-Hub-Signature-256`) for incoming Meta/WhatsApp webhooks + GET verification challenge.
  - Endpoints: `GET /health`, `POST /v1/alerts/dispatch`, `GET /v1/alerts/history`, `POST /v1/schedules`, `GET /v1/schedules`, `POST /v1/schedules/run`, `GET/POST /v1/webhooks/whatsapp`.
- **Persistent SQLite Task Queue & Conversation Memory (`agent_orchestrator/store.py`)**:
  - Retrying task queue (`pending` -> `completed` / `failed`) and per-session conversation memory.

## Quick Start

### Install
```bash
pip install -e ".[dev]"
```

### 1. Dispatch Multi-Channel Alerts (Python API)
```python
from agent_orchestrator import (
    AlertEnvelope,
    AlertGuard,
    AlertRouter,
    QuietHoursConfig,
    SQLiteOrchestratorStore,
)

store = SQLiteOrchestratorStore("orchestrator.db")
guard = AlertGuard(
    store,
    dedup_window_seconds=60,
    rule_cooldowns={"roas": 300, "cctv": 60},
    escalation_threshold=5,
    quiet_hours=QuietHoursConfig(enabled=True, start_hour=22, end_hour=6, timezone_name="Asia/Jakarta"),
)
router = AlertRouter(store=store, guard=guard)

# Synthetic CCTV motion alert (auto-failover WhatsApp -> Telegram on failure)
result = router.dispatch(
    AlertEnvelope(
        source="cctv.warehouse_a",
        title="Loading Bay Motion",
        body="Motion detected near Dock 2.",
        severity="warning",
        template="cctv_motion",
        dedup_key="cctv:warehouse_a:dock2",
        recipients={"whatsapp": "+6281234567890", "telegram": "-1001234567890"},
        metadata={"camera": "CAM-04", "zone": "Dock 2", "confidence": "94%"},
    )
)
print(result.status, result.delivered_channel)
```

### 2. CLI Usage
```bash
# Dispatch a ROAS anomaly alert
agent-orchestrator --db orchestrator.db dispatch-alert \
  --source roas.campaign_q4 \
  --title "ROAS Below Target" \
  --body "Review creatives and bid caps." \
  --severity warning \
  --template roas_anomaly \
  --whatsapp +6281234567890 \
  --telegram -1001234567890 \
  --metadata '{"campaign":"Promo Q4","current_roas":1.4,"threshold_roas":2.5,"spend":"IDR 3.5M"}'

# Register a daily WIB live-stream reminder (15 min before 19:00 WIB)
agent-orchestrator --db orchestrator.db add-schedule \
  --name "Evening Live Stream" \
  --category livestream \
  --recurrence daily \
  --timezone Asia/Jakarta \
  --time 19:00 \
  --reminder-offset 15 \
  --severity warning \
  --template livestream_reminder \
  --whatsapp +6281234567890 \
  --telegram -1001234567890 \
  --payload '{"host":"Host A","platform":"TikTok Live"}'

# Idempotently evaluate & dispatch due schedules
agent-orchestrator --db orchestrator.db run-schedules

# Start FastAPI server
WEBHOOK_SECRET=your_secret WEBHOOK_VERIFY_TOKEN=your_token \
  agent-orchestrator --db orchestrator.db serve --host 0.0.0.0 --port 8000
```

### 3. Next.js Dashboard (Optional)
```bash
npm install
npm run dev
```

## Running Tests & Lint
```bash
ruff check .
pytest -v
```

## License
MIT License - Copyright (c) 2026 Muhammad Naza Firmansyah
