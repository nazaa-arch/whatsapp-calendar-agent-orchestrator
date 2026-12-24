# Changelog

All notable changes to **whatsapp-calendar-agent-orchestrator** are documented in this file.

## [1.0.0] - 2026-12-24 (`update`)

### Added
- **Multi-Channel Alert Router (`agent_orchestrator/router.py`, `connectors.py`)**:
  - Unified `AlertEnvelope`, severity routing (`info`, `warning`, `critical`), built-in templates (`cctv_motion`, `roas_anomaly`, `livestream_reminder`, `attendance_digest`, `generic`), `TelegramConnector`, live/dry-run WhatsApp & Telegram delivery, and automatic **WhatsApp -> Telegram failover**.
- **Alert Fatigue Protection (`agent_orchestrator/guard.py`)**:
  - SQLite-backed sliding-window deduplication, per-rule rate-limit cooldowns with prefix matching, repeated-hit escalation window, and timezone-aware `Asia/Jakarta` (WIB) quiet hours with midnight wrap-around and critical breakthrough.
- **WIB Schedule Orchestrator (`agent_orchestrator/scheduler.py`)**:
  - Timezone-aware `once`, `daily`, `weekly`, and `interval` schedules with pre-event `reminder_offset_minutes` and SQLite `UNIQUE(occurrence_key)` idempotent delivery log.
- **Webhook Security & FastAPI / CLI (`agent_orchestrator/security.py`, `api.py`, `cli.py`)**:
  - Constant-time HMAC-SHA256 webhook verification (`X-Hub-Signature-256`), Meta GET challenge handler, `/health`, `/v1/alerts/dispatch`, `/v1/alerts/history`, `/v1/schedules`, `/v1/schedules/run`, `/v1/webhooks/whatsapp`, and extended CLI commands (`dispatch-alert`, `add-schedule`, `list-schedules`, `run-schedules`, `serve`).
- **Packaging & CI**:
  - Added `pyproject.toml`, expanded test suite to 20 `pytest` tests, and updated GitHub Actions CI to run `ruff check .` and `pytest -v` on Python 3.11 and 3.13.

## [0.1.1] - 2026-12-19 (`update`)

### Added
- GitHub Actions CI workflow (`.github/workflows/ci.yml`) running `unittest` on Python 3.11 and 3.13.
- CI status, update (`2026-12-19`), and MIT license badges in `README.md`.
- Repository `update` label and topic metadata for automated maintenance tracking.

### Verified
- All unit tests pass cleanly with `python -m unittest discover -s tests -v`.

## [0.1.0] - Kamis, 3 Desember 2026 (19.23 WIB)

### Added
- Initial MVP implementation for **WhatsApp & Calendar AI Agent Orchestrator Starter**.
