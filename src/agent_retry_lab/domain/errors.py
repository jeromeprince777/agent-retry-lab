"""Domain exception hierarchy separating pre-commit, post-commit, and policy errors."""

from agent_retry_lab.domain.enums import FaultPhase, FaultType


class AgentRetryLabError(Exception):
    """Base exception for all Agent Retry Lab errors."""


class ToolFaultError(AgentRetryLabError):
    """Base error raised by the fault simulation proxy."""

    def __init__(
        self,
        message: str,
        *,
        fault_type: FaultType,
        phase: FaultPhase,
    ) -> None:
        super().__init__(message)
        self.fault_type = fault_type
        self.phase = phase


class PreExecutionFaultError(ToolFaultError):
    """Raised when a fault prevented the target tool from running."""


class TransientToolError(PreExecutionFaultError):
    """Retryable pre-execution error (timeout, network error, 503)."""


class ValidationFaultError(PreExecutionFaultError):
    """Non-retryable pre-execution validation failure."""


class FatalToolError(PreExecutionFaultError):
    """Permanent pre-execution failure that should never be retried."""


class PostCommitFaultError(ToolFaultError):
    """Raised after the target tool committed its side effect durably."""


class LostResponseError(PostCommitFaultError):
    """Side effect committed, but response was dropped or timed out."""


class WorkerCrashError(PostCommitFaultError):
    """Side effect committed, but worker crashed before persisting receipt."""


class InterruptedExecutionError(PostCommitFaultError):
    """Execution interrupted mid-step leaving outcome ambiguous."""


class CorruptedPayloadError(ToolFaultError):
    """Tool returned a response that failed contract validation."""


class UnknownOutcomeError(AgentRetryLabError):
    """Raised when an operation cannot be safely retried without reconciliation."""


class PayloadConflictError(AgentRetryLabError):
    """Raised when an idempotency key is reused with a different payload hash."""


class PermissionDeniedError(AgentRetryLabError):
    """Raised when deterministic permission enforcement blocks a tool call."""


class RetryBudgetExceededError(AgentRetryLabError):
    """Raised when a session exhausts its retry budget."""


class CircuitBreakerOpenError(AgentRetryLabError):
    """Raised when a tool's circuit breaker is open."""


class OllamaUnavailableError(AgentRetryLabError):
    """Raised when the optional local Ollama service is unreachable or invalid."""
