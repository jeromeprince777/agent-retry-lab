"""Idempotency guard preventing duplicate execution and payload conflicts."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from pydantic import ValidationError

from agent_retry_lab.domain.clock import Clock, SystemClock
from agent_retry_lab.domain.enums import (
    FaultType,
    LedgerStatus,
    OutcomeStatus,
    RecoveryDecision,
)
from agent_retry_lab.domain.errors import (
    CorruptedPayloadError,
    FatalToolError,
    PayloadConflictError,
    PostCommitFaultError,
    PreExecutionFaultError,
    TransientToolError,
    ValidationFaultError,
)
from agent_retry_lab.domain.models import (
    AttachmentReceipt,
    ToolCallRequest,
    ToolCallResult,
)
from agent_retry_lab.simulation.oracle import TargetTool
from agent_retry_lab.storage.ledger import SqlExecutionLedger


def validate_receipt(tool_name: str, receipt: dict[str, Any]) -> dict[str, Any]:
    """Validate tool response payloads against their strict Pydantic contract."""
    if tool_name == "attach_file":
        return AttachmentReceipt.model_validate(receipt).model_dump()
    return receipt


class IdempotencyGuard:
    """Atomic claim-execute-reconcile wrapper around any ``TargetTool``.

    Enforces:
    - Stable call-identity keys (distinct identical calls still run separately).
    - Canonical payload-hash conflict detection.
    - Cached receipt replay on retries of completed calls.
    - Reconciliation via read-only status lookup on ambiguous outcomes.
    - Escalation to ``HUMAN_REVIEW_REQUIRED`` when lookup is unavailable.
    """

    def __init__(
        self,
        ledger: SqlExecutionLedger,
        target: TargetTool,
        *,
        clock: Clock | None = None,
        validate_responses: bool = True,
    ) -> None:
        self._ledger = ledger
        self._target = target
        self._clock: Clock = clock or SystemClock()
        self._validate_responses = validate_responses
        self._inflight_locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def _acquire_key_lock(self, key: str) -> AsyncIterator[None]:
        entry = self._inflight_locks.get(key)
        if entry is None:
            lock = asyncio.Lock()
            self._inflight_locks[key] = (lock, 1)
        else:
            lock, refcount = entry
            self._inflight_locks[key] = (lock, refcount + 1)
        try:
            async with lock:
                yield
        finally:
            current_lock, refcount = self._inflight_locks[key]
            if refcount <= 1:
                del self._inflight_locks[key]
            else:
                self._inflight_locks[key] = (current_lock, refcount - 1)

    async def execute_once(
        self,
        request: ToolCallRequest,
        *,
        strategy: str = "idempotency_recovery",
    ) -> ToolCallResult:
        """Execute ``request`` at most once per logical call identity."""
        identity = request.identity
        lock_key = f"{identity.scope}:{identity.idempotency_key}"
        started = self._clock.monotonic()

        async with self._acquire_key_lock(lock_key):
            try:
                claim = self._ledger.claim_operation(
                    identity=identity,
                    payload_hash=request.payload_hash,
                    strategy=strategy,
                )
            except PayloadConflictError as exc:
                self._ledger.ensure_session(identity.session_id, strategy=strategy)
                return ToolCallResult(
                    operation_id=identity.operation_id,
                    idempotency_key=identity.idempotency_key,
                    status=OutcomeStatus.CONFLICT,
                    attempts=0,
                    tool_calls_sent=0,
                    decision=RecoveryDecision.REJECT_CONFLICT,
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    claimed_success=False,
                    latency_ms=(self._clock.monotonic() - started) * 1000.0,
                )

            snap = claim.snapshot
            if not claim.claimed:
                return await self._handle_existing(
                    request=request,
                    status=snap.status,
                    receipt=snap.receipt,
                    attempts=snap.attempt_count,
                    started=started,
                )

            return await self._run_claimed(
                request=request,
                attempt_number=snap.attempt_count,
                started=started,
            )

    async def _handle_existing(
        self,
        *,
        request: ToolCallRequest,
        status: LedgerStatus,
        receipt: dict[str, Any] | None,
        attempts: int,
        started: float,
    ) -> ToolCallResult:
        identity = request.identity
        if status == LedgerStatus.COMPLETED and receipt is not None:
            self._ledger.record_attempt(
                operation_id=identity.operation_id,
                session_id=identity.session_id,
                attempt_number=attempts,
                decision=RecoveryDecision.RETURN_CACHED_RECEIPT,
                outcome=OutcomeStatus.SUCCEEDED,
                duration_ms=(self._clock.monotonic() - started) * 1000.0,
            )
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.SUCCEEDED,
                receipt=receipt,
                attempts=attempts,
                tool_calls_sent=0,
                replayed_from_cache=True,
                decision=RecoveryDecision.RETURN_CACHED_RECEIPT,
                claimed_success=True,
                latency_ms=(self._clock.monotonic() - started) * 1000.0,
            )

        if status == LedgerStatus.FAILED_FATAL:
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.FAILED_FATAL,
                attempts=attempts,
                tool_calls_sent=0,
                decision=RecoveryDecision.STOP_NON_RETRYABLE,
                error_message="Previous attempt failed permanently",
                claimed_success=False,
                latency_ms=(self._clock.monotonic() - started) * 1000.0,
            )

        if status == LedgerStatus.IN_PROGRESS:
            # Another worker currently owns this claim; do not overwrite its row.
            dur = (self._clock.monotonic() - started) * 1000.0
            self._ledger.record_attempt(
                operation_id=identity.operation_id,
                session_id=identity.session_id,
                attempt_number=attempts,
                decision=RecoveryDecision.ESCALATE_HUMAN_REVIEW,
                outcome=OutcomeStatus.UNKNOWN_OUTCOME,
                duration_ms=dur,
                error_message="Operation already in progress by another worker",
            )
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.UNKNOWN_OUTCOME,
                attempts=attempts,
                tool_calls_sent=0,
                decision=RecoveryDecision.ESCALATE_HUMAN_REVIEW,
                error_type="UnknownOutcomeError",
                error_message="Operation already in progress by another worker",
                claimed_success=False,
                latency_ms=dur,
            )

        return await self._reconcile_ambiguous(
            request=request,
            attempts=attempts,
            started=started,
            tool_calls_sent=0,
            cause="Previously claimed operation has unknown outcome",
            fault_type=None,
        )

    async def _run_claimed(
        self,
        *,
        request: ToolCallRequest,
        attempt_number: int,
        started: float,
    ) -> ToolCallResult:
        identity = request.identity
        try:
            raw_receipt = await self._target.execute(
                session_id=identity.session_id,
                payload=request.payload,
                idempotency_key=identity.idempotency_key,
            )
        except (ValidationFaultError, FatalToolError) as exc:
            self._ledger.mark_status(
                operation_id=identity.operation_id,
                status=LedgerStatus.FAILED_FATAL,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            dur = (self._clock.monotonic() - started) * 1000.0
            self._ledger.record_attempt(
                operation_id=identity.operation_id,
                session_id=identity.session_id,
                attempt_number=attempt_number,
                fault_type=exc.fault_type,
                decision=RecoveryDecision.STOP_NON_RETRYABLE,
                outcome=OutcomeStatus.FAILED_FATAL,
                duration_ms=dur,
                error_message=str(exc),
            )
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.FAILED_FATAL,
                attempts=attempt_number,
                tool_calls_sent=1,
                decision=RecoveryDecision.STOP_NON_RETRYABLE,
                error_type=type(exc).__name__,
                error_message=str(exc),
                claimed_success=False,
                latency_ms=dur,
            )
        except (TransientToolError, PreExecutionFaultError) as exc:
            self._ledger.mark_status(
                operation_id=identity.operation_id,
                status=LedgerStatus.FAILED_RETRYABLE,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            dur = (self._clock.monotonic() - started) * 1000.0
            self._ledger.record_attempt(
                operation_id=identity.operation_id,
                session_id=identity.session_id,
                attempt_number=attempt_number,
                fault_type=exc.fault_type,
                decision=RecoveryDecision.RETRY_WITH_BACKOFF,
                outcome=OutcomeStatus.FAILED_RETRYABLE,
                duration_ms=dur,
                error_message=str(exc),
            )
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.FAILED_RETRYABLE,
                attempts=attempt_number,
                tool_calls_sent=1,
                decision=RecoveryDecision.RETRY_WITH_BACKOFF,
                error_type=type(exc).__name__,
                error_message=str(exc),
                claimed_success=False,
                latency_ms=dur,
            )
        except PostCommitFaultError as exc:
            self._ledger.mark_status(
                operation_id=identity.operation_id,
                status=LedgerStatus.UNKNOWN_OUTCOME,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            return await self._reconcile_ambiguous(
                request=request,
                attempts=attempt_number,
                started=started,
                tool_calls_sent=1,
                cause=str(exc),
                fault_type=exc.fault_type,
            )
        except CorruptedPayloadError as exc:
            self._ledger.mark_status(
                operation_id=identity.operation_id,
                status=LedgerStatus.UNKNOWN_OUTCOME,
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            return await self._reconcile_ambiguous(
                request=request,
                attempts=attempt_number,
                started=started,
                tool_calls_sent=1,
                cause=str(exc),
                fault_type=exc.fault_type,
            )

        if self._validate_responses:
            try:
                validated = validate_receipt(identity.tool_name, raw_receipt)
            except ValidationError as exc:
                self._ledger.mark_status(
                    operation_id=identity.operation_id,
                    status=LedgerStatus.UNKNOWN_OUTCOME,
                    error_type="CorruptedPayloadError",
                    error_message=str(exc),
                )
                return await self._reconcile_ambiguous(
                    request=request,
                    attempts=attempt_number,
                    started=started,
                    tool_calls_sent=1,
                    cause=(
                        f"Receipt failed schema validation: {exc.error_count()} errors"
                    ),
                    fault_type=FaultType.CORRUPTED_PAYLOAD,
                )
        else:
            validated = raw_receipt

        self._ledger.mark_completed(
            operation_id=identity.operation_id,
            receipt=validated,
        )
        dur = (self._clock.monotonic() - started) * 1000.0
        self._ledger.record_attempt(
            operation_id=identity.operation_id,
            session_id=identity.session_id,
            attempt_number=attempt_number,
            decision=RecoveryDecision.EXECUTE_FIRST_TIME,
            outcome=OutcomeStatus.SUCCEEDED,
            duration_ms=dur,
        )
        return ToolCallResult(
            operation_id=identity.operation_id,
            idempotency_key=identity.idempotency_key,
            status=OutcomeStatus.SUCCEEDED,
            receipt=validated,
            attempts=attempt_number,
            tool_calls_sent=1,
            decision=RecoveryDecision.EXECUTE_FIRST_TIME,
            claimed_success=True,
            latency_ms=dur,
        )

    async def _reconcile_ambiguous(
        self,
        *,
        request: ToolCallRequest,
        attempts: int,
        started: float,
        tool_calls_sent: int,
        cause: str,
        fault_type: FaultType | None,
    ) -> ToolCallResult:
        identity = request.identity
        escalation_cause = cause
        if self._target.supports_status_lookup:
            try:
                found = await self._target.lookup_status(
                    idempotency_key=identity.idempotency_key
                )
            except Exception as exc:
                found = None
                escalation_cause = f"{cause}; status lookup failed: {exc}"
            if found is not None:
                if self._validate_responses:
                    try:
                        found = validate_receipt(identity.tool_name, found)
                    except ValidationError:
                        found = None
                if found is not None:
                    self._ledger.mark_completed(
                        operation_id=identity.operation_id,
                        receipt=found,
                    )
                    dur = (self._clock.monotonic() - started) * 1000.0
                    self._ledger.record_attempt(
                        operation_id=identity.operation_id,
                        session_id=identity.session_id,
                        attempt_number=attempts,
                        fault_type=fault_type,
                        decision=RecoveryDecision.LOOKUP_STATUS,
                        outcome=OutcomeStatus.SUCCEEDED,
                        duration_ms=dur,
                    )
                    return ToolCallResult(
                        operation_id=identity.operation_id,
                        idempotency_key=identity.idempotency_key,
                        status=OutcomeStatus.SUCCEEDED,
                        receipt=found,
                        attempts=attempts,
                        tool_calls_sent=tool_calls_sent,
                        replayed_from_cache=False,
                        decision=RecoveryDecision.LOOKUP_STATUS,
                        claimed_success=True,
                        latency_ms=dur,
                    )

        self._ledger.mark_status(
            operation_id=identity.operation_id,
            status=LedgerStatus.HUMAN_REVIEW_REQUIRED,
            error_type="UnknownOutcomeError",
            error_message=escalation_cause,
        )
        dur = (self._clock.monotonic() - started) * 1000.0
        self._ledger.record_attempt(
            operation_id=identity.operation_id,
            session_id=identity.session_id,
            attempt_number=attempts,
            fault_type=fault_type,
            decision=RecoveryDecision.ESCALATE_HUMAN_REVIEW,
            outcome=OutcomeStatus.HUMAN_REVIEW_REQUIRED,
            duration_ms=dur,
            error_message=escalation_cause,
        )
        return ToolCallResult(
            operation_id=identity.operation_id,
            idempotency_key=identity.idempotency_key,
            status=OutcomeStatus.HUMAN_REVIEW_REQUIRED,
            attempts=attempts,
            tool_calls_sent=tool_calls_sent,
            decision=RecoveryDecision.ESCALATE_HUMAN_REVIEW,
            error_type="UnknownOutcomeError",
            error_message=escalation_cause,
            claimed_success=False,
            latency_ms=dur,
        )
