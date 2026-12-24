"""FastAPI HTTP interface with HMAC webhook verification, alert dispatch, and schedule endpoints."""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import __version__
from .orchestrator import AgentOrchestrator
from .router import AlertEnvelope
from .security import verify_hmac_signature
from .store import SQLiteOrchestratorStore


class AlertDispatchRequest(BaseModel):
    source: str = Field(..., examples=["cctv.warehouse_a"])
    title: str = Field(..., examples=["Motion Detected - Loading Bay"])
    body: str = Field(..., examples=["Person detected near Dock 2 for 6s."])
    severity: Literal["info", "warning", "critical"] = "info"
    recipients: Dict[str, str] = Field(
        default_factory=dict,
        examples=[{"whatsapp": "+6281234567890", "telegram": "-1001234567890"}],
    )
    dedup_key: Optional[str] = None
    rule_key: Optional[str] = None
    template: str = "generic"
    metadata: Dict[str, Any] = Field(default_factory=dict)
    as_of: Optional[str] = None
    bypass_guard: bool = False


class ScheduleCreateRequest(BaseModel):
    name: str = Field(..., examples=["Evening Live Stream"])
    category: str = Field(..., examples=["livestream", "shift", "attendance_digest"])
    recurrence: Literal["once", "daily", "weekly", "interval"] = "daily"
    timezone_name: str = "Asia/Jakarta"
    time_of_day: Optional[str] = Field(default=None, examples=["19:00"])
    days_of_week: Optional[List[int]] = Field(default=None, examples=[[0, 1, 2, 3, 4]])
    interval_minutes: Optional[int] = None
    run_at: Optional[str] = None
    reminder_offset_minutes: int = 0
    severity: Literal["info", "warning", "critical"] = "info"
    template: str = "generic"
    recipients: Dict[str, str] = Field(default_factory=dict)
    payload: Dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class ScheduleRunRequest(BaseModel):
    as_of: Optional[str] = None


def _extract_whatsapp_messages(payload: Dict[str, Any]) -> List[Dict[str, str]]:
    """Extract normalized (sender, text) tuples from Meta Cloud API or generic webhook payloads."""
    extracted: List[Dict[str, str]] = []

    # Meta WhatsApp Cloud API format
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                sender = str(msg.get("from", ""))
                if sender and not sender.startswith("+"):
                    sender = f"+{sender}"
                text = str(msg.get("text", {}).get("body", "")).strip()
                if sender and text:
                    extracted.append({"sender": sender, "text": text})

    # Simplified custom webhook fallback
    if not extracted and "sender" in payload and "message" in payload:
        extracted.append(
            {"sender": str(payload["sender"]), "text": str(payload["message"])}
        )

    return extracted


def create_app(
    *,
    db_path: Optional[str] = None,
    webhook_secret: Optional[str] = None,
    verify_token: Optional[str] = None,
    orchestrator: Optional[AgentOrchestrator] = None,
) -> FastAPI:
    """Create a configured FastAPI application for multi-channel alert & schedule orchestration."""
    app = FastAPI(
        title="WhatsApp & Calendar Agent Orchestrator",
        version=__version__,
        description="Multi-channel alert router (WhatsApp + Telegram), deduplication guard, and WIB schedule orchestrator.",
    )

    if orchestrator is not None:
        orch = orchestrator
    else:
        resolved_db = db_path or os.environ.get("ORCHESTRATOR_DB", "orchestrator.db")
        orch = AgentOrchestrator(store=SQLiteOrchestratorStore(resolved_db))

    secret = webhook_secret if webhook_secret is not None else os.environ.get("WEBHOOK_SECRET", "")
    vtoken = verify_token if verify_token is not None else os.environ.get("WEBHOOK_VERIFY_TOKEN", "")

    app.state.orchestrator = orch
    app.state.webhook_secret = secret
    app.state.verify_token = vtoken

    @app.get("/health")
    def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "timezone": orch.scheduler.default_timezone,
            "channels": sorted(orch.connectors.keys()),
            "pending_tasks": len(orch.store.list_tasks(status="pending")),
            "active_schedules": len(orch.store.list_schedules(enabled_only=True)),
        }

    @app.post("/v1/alerts/dispatch")
    def dispatch_alert(req: AlertDispatchRequest) -> Dict[str, Any]:
        envelope = AlertEnvelope(
            source=req.source,
            title=req.title,
            body=req.body,
            severity=req.severity,
            recipients=req.recipients,
            dedup_key=req.dedup_key,
            rule_key=req.rule_key,
            template=req.template,
            metadata=req.metadata,
        )
        now_dt = datetime.fromisoformat(req.as_of) if req.as_of else None
        result = orch.router.dispatch(envelope, now=now_dt, bypass_guard=req.bypass_guard)
        return result.to_dict()

    @app.get("/v1/alerts/history")
    def alert_history(limit: int = Query(default=50, ge=1, le=200)) -> Dict[str, Any]:
        items = orch.store.list_alert_deliveries(limit=limit)
        return {"count": len(items), "items": items}

    @app.post("/v1/schedules")
    def create_schedule(req: ScheduleCreateRequest) -> Dict[str, Any]:
        try:
            record = orch.scheduler.add_schedule(
                name=req.name,
                category=req.category,
                recurrence=req.recurrence,
                recipients=req.recipients,
                timezone_name=req.timezone_name,
                time_of_day=req.time_of_day,
                days_of_week=req.days_of_week,
                interval_minutes=req.interval_minutes,
                run_at=req.run_at,
                reminder_offset_minutes=req.reminder_offset_minutes,
                severity=req.severity,
                template=req.template,
                payload=req.payload,
                enabled=req.enabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return record.__dict__

    @app.get("/v1/schedules")
    def list_schedules(enabled_only: bool = False) -> Dict[str, Any]:
        items = [s.__dict__ for s in orch.store.list_schedules(enabled_only=enabled_only)]
        return {"count": len(items), "items": items}

    @app.post("/v1/schedules/run")
    def run_schedules(req: Optional[ScheduleRunRequest] = None) -> Dict[str, Any]:
        as_of_dt = datetime.fromisoformat(req.as_of) if (req and req.as_of) else None
        summary = orch.scheduler.run_due_schedules(as_of=as_of_dt)
        return summary.to_dict()

    @app.get("/v1/webhooks/whatsapp")
    def verify_whatsapp_webhook(
        hub_mode: Optional[str] = Query(default=None, alias="hub.mode"),
        hub_verify_token: Optional[str] = Query(default=None, alias="hub.verify_token"),
        hub_challenge: Optional[str] = Query(default=None, alias="hub.challenge"),
    ) -> PlainTextResponse:
        if (
            hub_mode == "subscribe"
            and app.state.verify_token
            and hub_verify_token == app.state.verify_token
            and hub_challenge is not None
        ):
            return PlainTextResponse(content=hub_challenge, status_code=200)
        raise HTTPException(status_code=403, detail="Webhook verification failed.")

    @app.post("/v1/webhooks/whatsapp")
    async def receive_whatsapp_webhook(
        request: Request,
        x_hub_signature_256: Optional[str] = Header(default=None),
    ) -> Dict[str, Any]:
        raw_body = await request.body()
        if app.state.webhook_secret:
            if not verify_hmac_signature(app.state.webhook_secret, raw_body, x_hub_signature_256):
                raise HTTPException(status_code=401, detail="Invalid or missing HMAC signature.")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

        messages = _extract_whatsapp_messages(payload)
        routed = []
        for msg in messages:
            session_id = f"wa:{msg['sender']}"
            res = orch.handle_incoming_message(
                session_id=session_id,
                sender=msg["sender"],
                message=msg["text"],
            )
            routed.append(res)

        return {"verified": bool(app.state.webhook_secret), "messages_processed": len(routed), "routed": routed}

    return app
