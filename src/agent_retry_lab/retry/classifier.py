"""Deterministic failure classification separating safe retries from unknowns."""

from dataclasses import dataclass

from pydantic import ValidationError

from agent_retry_lab.domain.enums import FaultPhase, RecoveryDecision
from agent_retry_lab.domain.errors import (
    CorruptedPayloadError,
    FatalToolError,
    PayloadConflictError,
    PostCommitFaultError,
    TransientToolError,
    ValidationFaultError,
)


@dataclass(frozen=True, slots=True)
class FailureClassification:
    """Structured verdict on whether and how an error may be recovered."""

    retryable_without_idempotency: bool
    outcome_unknown: bool
    phase: FaultPhase | None
    decision: RecoveryDecision
    reason: str


def classify_failure(
    exc: BaseException,
    *,
    supports_status_lookup: bool = False,
) -> FailureClassification:
    """Classify an exception deterministically outside the LLM.

    Post-commit faults and corrupted payloads leave side effects ambiguous, so
    they must never trigger blind retries.
    """
    if isinstance(exc, PayloadConflictError):
        return FailureClassification(
            retryable_without_idempotency=False,
            outcome_unknown=False,
            phase=None,
            decision=RecoveryDecision.REJECT_CONFLICT,
            reason="Idempotency key reused with conflicting payload hash",
        )
    if isinstance(exc, (ValidationFaultError, FatalToolError)):
        return FailureClassification(
            retryable_without_idempotency=False,
            outcome_unknown=False,
            phase=FaultPhase.PRE_EXECUTION,
            decision=RecoveryDecision.STOP_NON_RETRYABLE,
            reason=f"Permanent pre-execution error: {exc}",
        )
    if isinstance(exc, TransientToolError):
        return FailureClassification(
            retryable_without_idempotency=True,
            outcome_unknown=False,
            phase=FaultPhase.PRE_EXECUTION,
            decision=RecoveryDecision.RETRY_WITH_BACKOFF,
            reason=f"Transient pre-execution error: {exc}",
        )
    if isinstance(exc, PostCommitFaultError):
        decision = (
            RecoveryDecision.LOOKUP_STATUS
            if supports_status_lookup
            else RecoveryDecision.ESCALATE_HUMAN_REVIEW
        )
        return FailureClassification(
            retryable_without_idempotency=False,
            outcome_unknown=True,
            phase=FaultPhase.POST_COMMIT,
            decision=decision,
            reason=f"Post-commit unknown outcome: {exc}",
        )
    if isinstance(exc, (CorruptedPayloadError, ValidationError)):
        decision = (
            RecoveryDecision.LOOKUP_STATUS
            if supports_status_lookup
            else RecoveryDecision.ESCALATE_HUMAN_REVIEW
        )
        return FailureClassification(
            retryable_without_idempotency=False,
            outcome_unknown=True,
            phase=FaultPhase.POST_CORRUPTION,
            decision=decision,
            reason=f"Post-execution response failed validation: {exc}",
        )
    decision = (
        RecoveryDecision.LOOKUP_STATUS
        if supports_status_lookup
        else RecoveryDecision.ESCALATE_HUMAN_REVIEW
    )
    return FailureClassification(
        retryable_without_idempotency=False,
        outcome_unknown=True,
        phase=None,
        decision=decision,
        reason=f"Unclassified exception treated as unknown outcome: {exc}",
    )
