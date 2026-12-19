"""Injectable clock protocol for deterministic timing and instant backoff tests."""

import asyncio
import time
from datetime import UTC, datetime
from typing import Protocol


class Clock(Protocol):
    """Clock abstraction enabling deterministic sleeps and timestamps."""

    def now_utc(self) -> datetime:
        """Return current timezone-aware UTC timestamp."""
        ...

    def monotonic(self) -> float:
        """Return monotonic seconds for duration measurements."""
        ...

    async def sleep(self, seconds: float) -> None:
        """Pause execution for ``seconds``."""
        ...


class SystemClock:
    """Real wall/monotonic clock backed by stdlib ``datetime`` and ``asyncio``."""

    def now_utc(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            await asyncio.sleep(seconds)


class FakeClock:
    """Deterministic test clock that records sleeps without blocking."""

    def __init__(self, start_epoch: float = 1_765_000_000.0) -> None:
        self._epoch = start_epoch
        self._monotonic = 0.0
        self.sleeps: list[float] = []

    def now_utc(self) -> datetime:
        return datetime.fromtimestamp(self._epoch, tz=UTC)

    def monotonic(self) -> float:
        return self._monotonic

    def advance(self, seconds: float) -> None:
        self._epoch += seconds
        self._monotonic += seconds

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.sleeps.append(seconds)
            self.advance(seconds)
