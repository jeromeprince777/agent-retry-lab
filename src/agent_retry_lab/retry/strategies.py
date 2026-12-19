"""Comparable execution strategies for benchmarks and experiments."""

import random

from pydantic import ValidationError

from agent_retry_lab.domain.clock import Clock, SystemClock
from agent_retry_lab.domain.enums import (
    FaultType,
    OutcomeStatus,
    RecoveryDecision,
    StrategyName,
)
from agent_retry_lab.domain.errors import (
    CorruptedPayloadError,
    PostCommitFaultError,
    ToolFaultError,
)
from agent_retry_lab.domain.models import ToolCallRequest, ToolCallResult
from agent_retry_lab.idempotency.guard import IdempotencyGuard, validate_receipt
from agent_retry_lab.retry.classifier import classify_failure
from agent_retry_lab.retry.policy import CircuitBreaker, RetryBudget, RetryPolicy
from agent_retry_lab.simulation.oracle import TargetTool
from agent_retry_lab.storage.ledger import SqlExecutionLedger


async def execute_with_strategy(
    *,
    strategy: StrategyName,
    request: ToolCallRequest,
    target: TargetTool,
    ledger: SqlExecutionLedger,
    clock: Clock | None = None,
    policy: RetryPolicy | None = None,
    budget: RetryBudget | None = None,
    breaker: CircuitBreaker | None = None,
) -> ToolCallResult:
    """Execute one logical request using the specified recovery strategy."""
    active_clock = clock or SystemClock()
    active_policy = policy or RetryPolicy(max_attempts=3)
    active_budget = budget or RetryBudget(max_retries=10)
    active_breaker = breaker or CircuitBreaker(clock=active_clock)
    rng = random.Random(active_policy.seed)

    if strategy == StrategyName.NAIVE_RETRY:
        return await _run_blind_retry(
            request=request,
            target=target,
            ledger=ledger,
            clock=active_clock,
            max_attempts=active_policy.max_attempts,
            fixed_delay=0.0,
            use_exp_backoff=False,
            use_jitter=False,
            rng=rng,
            validate_output=False,
            strategy_name=strategy.value,
        )
    if strategy == StrategyName.FIXED_RETRY:
        return await _run_blind_retry(
            request=request,
            target=target,
            ledger=ledger,
            clock=active_clock,
            max_attempts=active_policy.max_attempts,
            fixed_delay=active_policy.base_delay_seconds,
            use_exp_backoff=False,
            use_jitter=False,
            rng=rng,
            validate_output=False,
            strategy_name=strategy.value,
        )
    if strategy == StrategyName.EXPONENTIAL_BACKOFF:
        return await _run_blind_retry(
            request=request,
            target=target,
            ledger=ledger,
            clock=active_clock,
            max_attempts=active_policy.max_attempts,
            fixed_delay=active_policy.base_delay_seconds,
            use_exp_backoff=True,
            use_jitter=active_policy.use_jitter,
            rng=rng,
            validate_output=True,
            strategy_name=strategy.value,
        )

    # IDEMPOTENCY_RECOVERY and AGENT_ASSISTED_RECOVERY enforce deterministic safety.
    guard = IdempotencyGuard(
        ledger=ledger,
        target=target,
        clock=active_clock,
        validate_responses=True,
    )
    return await _run_safe_idempotent_retry(
        request=request,
        guard=guard,
        ledger=ledger,
        clock=active_clock,
        policy=active_policy,
        budget=active_budget,
        breaker=active_breaker,
        rng=rng,
        strategy_name=strategy.value,
    )


async def _run_blind_retry(
    *,
    request: ToolCallRequest,
    target: TargetTool,
    ledger: SqlExecutionLedger,
    clock: Clock,
    max_attempts: int,
    fixed_delay: float,
    use_exp_backoff: bool,
    use_jitter: bool,
    rng: random.Random,
    validate_output: bool,
    strategy_name: str,
) -> ToolCallResult:
    """Deliberately naive/blind baseline strategies used for comparison."""
    identity = request.identity
    started = clock.monotonic()
    ledger.ensure_session(identity.session_id, strategy=strategy_name)
    calls_sent = 0
    last_error: BaseException | None = None

    for attempt in range(1, max_attempts + 1):
        calls_sent += 1
        attempt_started = clock.monotonic()
        try:
            receipt = await target.execute(
                session_id=identity.session_id,
                payload=request.payload,
                idempotency_key=None,
            )
            if validate_output:
                receipt = validate_receipt(identity.tool_name, receipt)
            dur = (clock.monotonic() - started) * 1000.0
            ledger.append_audit_event(
                session_id=identity.session_id,
                operation_id=identity.operation_id,
                event_type="blind_attempt_succeeded",
                tool_name=identity.tool_name,
                attempt_number=attempt,
                decision=RecoveryDecision.EXECUTE_FIRST_TIME.value,
                outcome=OutcomeStatus.SUCCEEDED.value,
                duration_ms=(clock.monotonic() - attempt_started) * 1000.0,
            )
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.SUCCEEDED,
                receipt=receipt,
                attempts=attempt,
                tool_calls_sent=calls_sent,
                decision=(
                    RecoveryDecision.EXECUTE_FIRST_TIME
                    if attempt == 1
                    else RecoveryDecision.RETRY_WITH_BACKOFF
                ),
                claimed_success=True,
                latency_ms=dur,
            )
        except (ToolFaultError, ValidationError) as exc:
            last_error = exc
            fault_name = (
                exc.fault_type.value
                if isinstance(exc, ToolFaultError)
                else FaultType.CORRUPTED_PAYLOAD.value
            )
            ledger.append_audit_event(
                session_id=identity.session_id,
                operation_id=identity.operation_id,
                event_type="blind_attempt_failed",
                tool_name=identity.tool_name,
                attempt_number=attempt,
                fault_type=fault_name,
                decision=RecoveryDecision.RETRY_WITH_BACKOFF.value,
                outcome=OutcomeStatus.FAILED_RETRYABLE.value,
                duration_ms=(clock.monotonic() - attempt_started) * 1000.0,
            )
            if attempt < max_attempts:
                delay = fixed_delay
                if use_exp_backoff:
                    delay = min(2.0, fixed_delay * (2 ** (attempt - 1)))
                    if use_jitter:
                        delay = rng.uniform(0.0, delay)
                await clock.sleep(delay)

    dur = (clock.monotonic() - started) * 1000.0
    is_unknown = isinstance(
        last_error, (PostCommitFaultError, CorruptedPayloadError, ValidationError)
    )
    return ToolCallResult(
        operation_id=identity.operation_id,
        idempotency_key=identity.idempotency_key,
        status=OutcomeStatus.UNKNOWN_OUTCOME
        if is_unknown
        else OutcomeStatus.FAILED_FATAL,
        attempts=max_attempts,
        tool_calls_sent=calls_sent,
        decision=RecoveryDecision.STOP_NON_RETRYABLE,
        error_type=type(last_error).__name__ if last_error else None,
        error_message=str(last_error) if last_error else None,
        claimed_success=False,
        latency_ms=dur,
    )


async def _run_safe_idempotent_retry(
    *,
    request: ToolCallRequest,
    guard: IdempotencyGuard,
    ledger: SqlExecutionLedger,
    clock: Clock,
    policy: RetryPolicy,
    budget: RetryBudget,
    breaker: CircuitBreaker,
    rng: random.Random,
    strategy_name: str,
) -> ToolCallResult:
    """Retry only pre-execution retryable errors; never blind-retry unknowns."""
    identity = request.identity
    started = clock.monotonic()
    total_tool_calls = 0

    for attempt in range(1, policy.max_attempts + 1):
        if not breaker.allow_request():
            ledger.ensure_session(identity.session_id, strategy=strategy_name)
            return ToolCallResult(
                operation_id=identity.operation_id,
                idempotency_key=identity.idempotency_key,
                status=OutcomeStatus.HUMAN_REVIEW_REQUIRED,
                attempts=attempt - 1,
                tool_calls_sent=total_tool_calls,
                decision=RecoveryDecision.CIRCUIT_OPEN,
                error_type="CircuitBreakerOpenError",
                error_message="Circuit breaker open; skipping tool execution",
                claimed_success=False,
                latency_ms=(clock.monotonic() - started) * 1000.0,
            )

        result = await guard.execute_once(request, strategy=strategy_name)
        total_tool_calls += result.tool_calls_sent

        if result.status == OutcomeStatus.SUCCEEDED:
            breaker.record_success()
            return result.model_copy(
                update={
                    "tool_calls_sent": total_tool_calls,
                    "latency_ms": (clock.monotonic() - started) * 1000.0,
                }
            )

        if result.status in {
            OutcomeStatus.CONFLICT,
            OutcomeStatus.FAILED_FATAL,
            OutcomeStatus.HUMAN_REVIEW_REQUIRED,
            OutcomeStatus.UNKNOWN_OUTCOME,
            OutcomeStatus.DENIED,
        }:
            if result.status != OutcomeStatus.CONFLICT:
                breaker.record_failure()
            return result.model_copy(
                update={
                    "tool_calls_sent": total_tool_calls,
                    "latency_ms": (clock.monotonic() - started) * 1000.0,
                }
            )

        # Only FAILED_RETRYABLE (proven pre-execution failure) reaches here.
        breaker.record_failure()
        if attempt >= policy.max_attempts:
            return result.model_copy(
                update={
                    "decision": RecoveryDecision.STOP_NON_RETRYABLE,
                    "tool_calls_sent": total_tool_calls,
                    "latency_ms": (clock.monotonic() - started) * 1000.0,
                }
            )
        if not budget.consume():
            return result.model_copy(
                update={
                    "decision": RecoveryDecision.STOP_BUDGET_EXHAUSTED,
                    "error_type": "RetryBudgetExceededError",
                    "error_message": "Session retry budget exhausted",
                    "tool_calls_sent": total_tool_calls,
                    "latency_ms": (clock.monotonic() - started) * 1000.0,
                }
            )
        await clock.sleep(policy.compute_delay(attempt, rng))

    raise RuntimeError("Unreachable retry loop state")


__all__ = ["classify_failure", "execute_with_strategy"]
