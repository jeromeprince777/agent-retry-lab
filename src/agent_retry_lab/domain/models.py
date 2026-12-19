"""Core domain models, operation identity, and canonical payload hashing."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agent_retry_lab.domain.enums import (
    FaultPhase,
    FaultType,
    OutcomeStatus,
    RecoveryDecision,
)


def canonical_json(payload: dict[str, Any]) -> str:
    """Serialize a JSON-compatible mapping deterministically."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def canonical_payload_hash(payload: dict[str, Any]) -> str:
    """Compute a stable SHA-256 hex digest regardless of dictionary key order."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def derive_idempotency_key(
    *,
    session_id: str,
    step_id: str,
    tool_call_id: str,
    tool_name: str,
) -> str:
    """Derive a stable key from call identity — not payload contents.

    Using call identity ensures retries of the same logical tool call deduplicate,
    while two intentional calls with identical content still execute independently.
    """
    raw = f"{session_id}:{step_id}:{tool_name}:{tool_call_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class OperationIdentity(BaseModel):
    """Stable identity of one logical tool invocation."""

    model_config = ConfigDict(frozen=True)

    session_id: str = Field(min_length=1)
    step_id: str = Field(min_length=1)
    tool_call_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    scope: str = Field(default="default", min_length=1)

    @property
    def idempotency_key(self) -> str:
        return derive_idempotency_key(
            session_id=self.session_id,
            step_id=self.step_id,
            tool_call_id=self.tool_call_id,
            tool_name=self.tool_name,
        )

    @property
    def operation_id(self) -> str:
        return f"op_{self.scope}_{self.idempotency_key}"


class AttachmentPayload(BaseModel):
    """Input schema for the synthetic ``attach_file`` tool."""

    model_config = ConfigDict(frozen=True)

    filename: str = Field(min_length=1, max_length=255)
    content_sha256: str = Field(min_length=64, max_length=64)
    size_bytes: int = Field(ge=0)
    mime_type: str = Field(default="application/octet-stream", min_length=1)


class AttachmentReceipt(BaseModel):
    """Contract-validated response returned by ``attach_file``.

    Required fields without defaults catch post-execution truncation or
    field-removal faults immediately via Pydantic validation.
    """

    model_config = ConfigDict(frozen=True)

    attachment_id: int = Field(ge=1)
    session_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    content_sha256: str = Field(min_length=64, max_length=64)
    size_bytes: int = Field(ge=0)
    status: str = Field(pattern=r"^attached$")
    created_at: str = Field(min_length=1)


class ToolCallRequest(BaseModel):
    """Envelope passed through the idempotency guard, retry engine, and proxy."""

    model_config = ConfigDict(frozen=True)

    identity: OperationIdentity
    payload: dict[str, Any]
    expected_side_effects: int = Field(default=1, ge=0)

    @property
    def payload_hash(self) -> str:
        return canonical_payload_hash(self.payload)


class ToolCallResult(BaseModel):
    """Structured outcome returned to callers and recorded in audit trails."""

    model_config = ConfigDict(frozen=True)

    operation_id: str
    idempotency_key: str
    status: OutcomeStatus
    receipt: dict[str, Any] | None = None
    attempts: int = Field(ge=0)
    tool_calls_sent: int = Field(ge=0)
    replayed_from_cache: bool = False
    decision: RecoveryDecision
    error_message: str | None = None
    error_type: str | None = None
    claimed_success: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)


class FaultSpec(BaseModel):
    """Declarative specification of a single injectable fault."""

    model_config = ConfigDict(frozen=True)

    fault_type: FaultType
    phase: FaultPhase
    message: str = "Injected synthetic fault"
    delay_seconds: float = Field(default=0.0, ge=0.0)
    corruption_mode: str = Field(default="truncate_filename")
    partial_ratio: float = Field(default=0.5, gt=0.0, le=1.0)


class ExecutionEvent(BaseModel):
    """Structured attempt-level event recorded during execution."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    operation_id: str
    tool_name: str
    attempt: int = Field(ge=1)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    duration_ms: float = Field(default=0.0, ge=0.0)
    fault_type: FaultType | None = None
    decision: RecoveryDecision
    outcome: OutcomeStatus
    details: dict[str, Any] = Field(default_factory=dict)
