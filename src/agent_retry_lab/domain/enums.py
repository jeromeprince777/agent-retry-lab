"""Core domain enums for fault simulation, execution tracking, and recovery."""

from enum import StrEnum


class FaultPhase(StrEnum):
    """Where a fault occurs relative to the target tool's side-effect commit."""

    PRE_EXECUTION = "pre_execution"
    POST_COMMIT = "post_commit"
    POST_CORRUPTION = "post_corruption"


class FaultType(StrEnum):
    """Supported synthetic fault classes."""

    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    SERVICE_UNAVAILABLE = "service_unavailable"
    VALIDATION_ERROR = "validation_error"
    LOST_RESPONSE = "lost_response"
    WORKER_CRASH = "worker_crash"
    DELAYED_RESPONSE = "delayed_response"
    PARTIAL_FAILURE = "partial_failure"
    CORRUPTED_PAYLOAD = "corrupted_payload"
    DUPLICATE_REQUEST = "duplicate_request"
    INTERRUPTED = "interrupted"


class OutcomeStatus(StrEnum):
    """Final caller-visible outcome of an operation."""

    SUCCEEDED = "succeeded"
    FAILED_RETRYABLE = "failed_retryable"
    FAILED_FATAL = "failed_fatal"
    UNKNOWN_OUTCOME = "unknown_outcome"
    HUMAN_REVIEW_REQUIRED = "human_review_required"
    CONFLICT = "conflict"
    DENIED = "denied"


class LedgerStatus(StrEnum):
    """Persistent state machine status for an idempotent operation record."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED_RETRYABLE = "failed_retryable"
    FAILED_FATAL = "failed_fatal"
    UNKNOWN_OUTCOME = "unknown_outcome"
    HUMAN_REVIEW_REQUIRED = "human_review_required"


class RecoveryDecision(StrEnum):
    """Deterministic action chosen by the retry/recovery engine."""

    EXECUTE_FIRST_TIME = "execute_first_time"
    RETURN_CACHED_RECEIPT = "return_cached_receipt"
    RETRY_WITH_BACKOFF = "retry_with_backoff"
    LOOKUP_STATUS = "lookup_status"
    ESCALATE_HUMAN_REVIEW = "escalate_human_review"
    STOP_NON_RETRYABLE = "stop_non_retryable"
    STOP_BUDGET_EXHAUSTED = "stop_budget_exhausted"
    CIRCUIT_OPEN = "circuit_open"
    REJECT_CONFLICT = "reject_conflict"
    DENY_PERMISSION = "deny_permission"


class StrategyName(StrEnum):
    """Built-in retry and recovery strategies compared in benchmarks."""

    NAIVE_RETRY = "naive_retry"
    FIXED_RETRY = "fixed_retry"
    EXPONENTIAL_BACKOFF = "exponential_backoff"
    IDEMPOTENCY_RECOVERY = "idempotency_recovery"
    AGENT_ASSISTED_RECOVERY = "agent_assisted_recovery"


__all__ = [
    "FaultPhase",
    "FaultType",
    "LedgerStatus",
    "OutcomeStatus",
    "RecoveryDecision",
    "StrategyName",
]
