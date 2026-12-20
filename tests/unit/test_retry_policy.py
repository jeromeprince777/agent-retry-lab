"""Unit tests for failure classification, retry policy, budget, and circuit breaker."""

import random

import pytest
from pydantic import ValidationError

from agent_retry_lab.domain import (
    AttachmentReceipt,
    CorruptedPayloadError,
    FakeClock,
    FaultPhase,
    FaultType,
    LostResponseError,
    PayloadConflictError,
    RecoveryDecision,
    TransientToolError,
    ValidationFaultError,
)
from agent_retry_lab.retry import (
    CircuitBreaker,
    CircuitState,
    RetryBudget,
    RetryPolicy,
    classify_failure,
)


def test_classifier_distinguishes_safe_retries_from_unknowns() -> None:
    transient = classify_failure(
        TransientToolError(
            "timeout", fault_type=FaultType.TIMEOUT, phase=FaultPhase.PRE_EXECUTION
        )
    )
    assert transient.retryable_without_idempotency is True
    assert transient.decision == RecoveryDecision.RETRY_WITH_BACKOFF

    lost_no_lookup = classify_failure(
        LostResponseError(
            "dropped", fault_type=FaultType.LOST_RESPONSE, phase=FaultPhase.POST_COMMIT
        ),
        supports_status_lookup=False,
    )
    assert lost_no_lookup.retryable_without_idempotency is False
    assert lost_no_lookup.outcome_unknown is True
    assert lost_no_lookup.decision == RecoveryDecision.ESCALATE_HUMAN_REVIEW

    lost_with_lookup = classify_failure(
        LostResponseError(
            "dropped", fault_type=FaultType.LOST_RESPONSE, phase=FaultPhase.POST_COMMIT
        ),
        supports_status_lookup=True,
    )
    assert lost_with_lookup.decision == RecoveryDecision.LOOKUP_STATUS

    validation = classify_failure(
        ValidationFaultError(
            "bad input",
            fault_type=FaultType.VALIDATION_ERROR,
            phase=FaultPhase.PRE_EXECUTION,
        )
    )
    assert validation.retryable_without_idempotency is False
    assert validation.decision == RecoveryDecision.STOP_NON_RETRYABLE

    conflict = classify_failure(PayloadConflictError("mismatch"))
    assert conflict.decision == RecoveryDecision.REJECT_CONFLICT

    corrupt = classify_failure(
        CorruptedPayloadError(
            "truncated",
            fault_type=FaultType.CORRUPTED_PAYLOAD,
            phase=FaultPhase.POST_CORRUPTION,
        ),
        supports_status_lookup=True,
    )
    assert corrupt.outcome_unknown is True
    assert corrupt.decision == RecoveryDecision.LOOKUP_STATUS

    try:
        AttachmentReceipt.model_validate({})
    except ValidationError as exc:
        verdict = classify_failure(exc, supports_status_lookup=False)
        assert verdict.outcome_unknown is True


def test_exponential_backoff_and_jitter_are_seeded_and_bounded() -> None:
    policy = RetryPolicy(base_delay_seconds=0.1, max_delay_seconds=0.5, use_jitter=True)
    r1 = random.Random(7)
    r2 = random.Random(7)
    seq1 = [policy.compute_delay(a, r1) for a in (1, 2, 3, 4)]
    seq2 = [policy.compute_delay(a, r2) for a in (1, 2, 3, 4)]
    assert seq1 == seq2
    assert all(0.0 <= d <= 0.5 for d in seq1)

    no_jitter = RetryPolicy(
        base_delay_seconds=0.1, max_delay_seconds=0.3, use_jitter=False
    )
    assert no_jitter.compute_delay(1, random.Random(1)) == 0.1
    assert no_jitter.compute_delay(2, random.Random(1)) == 0.2
    assert no_jitter.compute_delay(3, random.Random(1)) == 0.3


def test_retry_budget_caps_total_retries() -> None:
    budget = RetryBudget(max_retries=2)
    assert budget.consume() is True
    assert budget.consume() is True
    assert budget.consume() is False
    assert budget.remaining == 0


def test_circuit_breaker_opens_and_recovers() -> None:
    clock = FakeClock()
    breaker = CircuitBreaker(
        failure_threshold=2, recovery_timeout_seconds=5.0, clock=clock
    )

    def _state(cb: CircuitBreaker) -> CircuitState:
        return cb.state

    assert breaker.allow_request() is True
    breaker.record_failure()
    assert _state(breaker) == CircuitState.CLOSED
    breaker.record_failure()
    assert _state(breaker) == CircuitState.OPEN
    assert breaker.allow_request() is False

    clock.advance(5.0)
    assert breaker.allow_request() is True
    assert _state(breaker) == CircuitState.HALF_OPEN
    # While the single probe request is in flight, concurrent callers are blocked.
    assert breaker.allow_request() is False
    breaker.record_failure()
    assert _state(breaker) == CircuitState.OPEN

    clock.advance(5.0)
    assert breaker.allow_request() is True
    assert _state(breaker) == CircuitState.HALF_OPEN
    breaker.record_success()
    assert _state(breaker) == CircuitState.CLOSED


def test_retry_policy_and_budget_validate_bounds() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        RetryPolicy(max_attempts=0)
    with pytest.raises(ValueError, match="base_delay_seconds"):
        RetryPolicy(base_delay_seconds=-0.1)
    with pytest.raises(ValueError, match="max_delay_seconds"):
        RetryPolicy(base_delay_seconds=1.0, max_delay_seconds=0.5)
    with pytest.raises(ValueError, match="max_retries"):
        RetryBudget(max_retries=-1)
