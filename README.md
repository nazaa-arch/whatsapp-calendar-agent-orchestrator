# WhatsApp & Calendar AI Agent Orchestrator Starter

[![CI](https://github.com/nazaa-arch/whatsapp-calendar-agent-orchestrator/actions/workflows/ci.yml/badge.svg)](https://github.com/nazaa-arch/whatsapp-calendar-agent-orchestrator/actions/workflows/ci.yml) ![Update](https://img.shields.io/badge/label-update%20%7C%202026--12--19-2ea44f) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

Starter orkestrator AI Agent berbasis **TypeScript/Next.js + Python** dengan **persistent SQLite task queue**, **conversation memory**, dan konektor pluggable untuk **WhatsApp, Email, dan Calendar**.

## Fitur Utama / Key Features
- **Persistent SQLite Task Queue (`agent_orchestrator/store.py`)**: Menyimpan antrean task terjadwal (`pending` -> `completed` / `failed`) dengan retry otomatis tanpa dependensi eksternal.
- **Conversation Memory**: Menyimpan histori percakapan per `session_id` untuk konteks multi-turn agent.
- **Pluggable Connectors (`agent_orchestrator/connectors.py`)**: Dispatcher modular untuk WhatsApp (validasi E.164), Email, dan Calendar Event.
- **Intent Router & CLI (`agent_orchestrator/cli.py`)**: Menjadwalkan, menjalankan, dan menginspeksi task langsung dari terminal.
- **Next.js 15 Dashboard & API Route (`src/app/`)**: UI untuk menjadwalkan dan memantau antrean task via `/api/tasks`.

## Instalasi & Penggunaan / Installation & Usage

### Python Orchestrator CLI (Zero Dependencies)
```bash
python -m agent_orchestrator.cli --db orchestrator.db schedule \
  --channel whatsapp \
  --recipient +6281234567890 \
  --action send_reminder \
  --payload '{"text": "Halo! Pengingat meeting jam 10.00 WIB."}' \
  --session demo_session

python -m agent_orchestrator.cli --db orchestrator.db run
python -m agent_orchestrator.cli --db orchestrator.db list
python -m agent_orchestrator.cli --db orchestrator.db memory --session demo_session
```

### Next.js Dashboard
```bash
npm install
npm run dev
```

## Menjalankan Pengujian / Running Tests
```bash
python -m unittest discover -s tests -v
```

## License
MIT License - Copyright (c) 2026 Muhammad Naza Firmansyah
