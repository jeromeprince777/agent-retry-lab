"""Redacted structured execution audit trail."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_retry_lab.storage.ledger import SqlExecutionLedger

REDACTED_VALUE = "[REDACTED]"
SENSITIVE_KEY_MARKERS = (
    "api_key",
    "apikey",
    "token",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "private_key",
    "credential",
    "reasoning",
    "chain_of_thought",
    "raw_thought",
    "system_prompt",
)


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in SENSITIVE_KEY_MARKERS)


def redact_value(value: Any, *, key_name: str | None = None) -> Any:
    """Recursively redact secrets and private reasoning fields from audit payloads."""
    if key_name is not None and _is_sensitive_key(key_name):
        return REDACTED_VALUE
    if isinstance(value, dict):
        return {str(k): redact_value(v, key_name=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    return value


def redact_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``payload`` with sensitive keys replaced by ``[REDACTED]``."""
    redacted = redact_value(payload)
    assert isinstance(redacted, dict)
    return redacted


class StructuredAuditLogger:
    """Writes redacted structured events to the execution ledger and optional JSONL."""

    def __init__(
        self,
        ledger: SqlExecutionLedger,
        *,
        jsonl_path: Path | str | None = None,
    ) -> None:
        self._ledger = ledger
        self._jsonl_path = Path(jsonl_path) if jsonl_path is not None else None
        if self._jsonl_path is not None:
            self._jsonl_path.parent.mkdir(parents=True, exist_ok=True)

    def log(
        self,
        *,
        session_id: str,
        event_type: str,
        operation_id: str | None = None,
        tool_name: str | None = None,
        attempt_number: int | None = None,
        fault_type: str | None = None,
        decision: str | None = None,
        outcome: str | None = None,
        duration_ms: float = 0.0,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        safe_payload = redact_mapping(payload or {})
        self._ledger.append_audit_event(
            session_id=session_id,
            event_type=event_type,
            operation_id=operation_id,
            tool_name=tool_name,
            attempt_number=attempt_number,
            fault_type=fault_type,
            decision=decision,
            outcome=outcome,
            duration_ms=duration_ms,
            payload_redacted=safe_payload,
        )
        record: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "session_id": session_id,
            "event_type": event_type,
            "operation_id": operation_id,
            "tool_name": tool_name,
            "attempt_number": attempt_number,
            "fault_type": fault_type,
            "decision": decision,
            "outcome": outcome,
            "duration_ms": round(duration_ms, 3),
            "payload": safe_payload,
        }
        if self._jsonl_path is not None:
            with self._jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True) + "\n")
        return record
