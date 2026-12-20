"""Retry policy, backoff with jitter, retry budgets, and circuit breaker."""

import random
from dataclasses import dataclass, field
from enum import StrEnum

from agent_retry_lab.domain.clock import Clock, SystemClock


class CircuitState(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Configurable retry limits and backoff parameters."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.05
    max_delay_seconds: float = 2.0
    use_jitter: bool = True
    seed: int = 42
    allow_blind_unknown_retry: bool = False

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if self.base_delay_seconds < 0:
            raise ValueError("base_delay_seconds must be >= 0")
        if self.max_delay_seconds < self.base_delay_seconds:
            raise ValueError("max_delay_seconds must be >= base_delay_seconds")

    def compute_delay(self, attempt: int, rng: random.Random) -> float:
        """Compute delay before retrying after failed 1-based ``attempt``."""
        exp_delay = min(
            self.max_delay_seconds,
            self.base_delay_seconds * (2 ** max(0, attempt - 1)),
        )
        if not self.use_jitter:
            return exp_delay
        # Full jitter avoids synchronized retry storms across concurrent workers.
        return rng.uniform(0.0, exp_delay)


@dataclass(slots=True)
class RetryBudget:
    """Caps total retries allowed within a session to prevent retry storms."""

    max_retries: int = 10
    used_retries: int = 0

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ValueError("max_retries must be >= 0")

    def can_consume(self) -> bool:
        return self.used_retries < self.max_retries

    def consume(self) -> bool:
        if not self.can_consume():
            return False
        self.used_retries += 1
        return True

    @property
    def remaining(self) -> int:
        return max(0, self.max_retries - self.used_retries)


@dataclass(slots=True)
class CircuitBreaker:
    """Simple deterministic circuit breaker protecting degraded tools."""

    failure_threshold: int = 3
    recovery_timeout_seconds: float = 10.0
    clock: Clock = field(default_factory=SystemClock)
    state: CircuitState = CircuitState.CLOSED
    consecutive_failures: int = 0
    opened_at: float | None = None
    _half_open_in_flight: bool = field(default=False, init=False, repr=False)

    def allow_request(self) -> bool:
        if self.state == CircuitState.CLOSED:
            return True
        if self.state == CircuitState.OPEN:
            if (
                self.opened_at is not None
                and self.clock.monotonic() - self.opened_at
                >= self.recovery_timeout_seconds
            ):
                self.state = CircuitState.HALF_OPEN
                self._half_open_in_flight = True
                return True
            return False
        # HALF_OPEN permits a single probe request at a time.
        if self._half_open_in_flight:
            return False
        self._half_open_in_flight = True
        return True

    def record_success(self) -> None:
        self.consecutive_failures = 0
        self.opened_at = None
        self._half_open_in_flight = False
        self.state = CircuitState.CLOSED

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        self._half_open_in_flight = False
        if (
            self.state == CircuitState.HALF_OPEN
            or self.consecutive_failures >= self.failure_threshold
        ):
            self.state = CircuitState.OPEN
            self.opened_at = self.clock.monotonic()
