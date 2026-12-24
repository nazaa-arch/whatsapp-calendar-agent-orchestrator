"""WhatsApp & Calendar AI Agent Orchestrator."""

__version__ = "1.0.0"

from .connectors import (
    BaseConnector,
    CalendarConnector,
    ConnectorResult,
    EmailConnector,
    TelegramConnector,
    WhatsAppConnector,
)
from .guard import AlertGuard, GuardDecision, QuietHoursConfig, escalate_severity
from .orchestrator import AgentOrchestrator
from .router import AlertEnvelope, AlertRouter, DispatchResult, RoutingPolicy
from .scheduler import ScheduleOrchestrator, ScheduleRunSummary
from .security import sign_payload, verify_hmac_signature
from .store import ScheduleRecord, SQLiteOrchestratorStore, TaskRecord

__all__ = [
    "__version__",
    "AgentOrchestrator",
    "AlertEnvelope",
    "AlertGuard",
    "AlertRouter",
    "BaseConnector",
    "CalendarConnector",
    "ConnectorResult",
    "DispatchResult",
    "EmailConnector",
    "GuardDecision",
    "QuietHoursConfig",
    "RoutingPolicy",
    "ScheduleOrchestrator",
    "ScheduleRecord",
    "ScheduleRunSummary",
    "SQLiteOrchestratorStore",
    "TaskRecord",
    "TelegramConnector",
    "WhatsAppConnector",
    "escalate_severity",
    "sign_payload",
    "verify_hmac_signature",
]
