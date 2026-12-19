"""Configurable, seeded fault injection proxy wrapping any synthetic TargetTool."""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from agent_retry_lab.domain.clock import Clock, SystemClock
from agent_retry_lab.domain.enums import FaultPhase, FaultType
from agent_retry_lab.domain.errors import (
    CorruptedPayloadError,
    FatalToolError,
    InterruptedExecutionError,
    LostResponseError,
    TransientToolError,
    ValidationFaultError,
    WorkerCrashError,
)
from agent_retry_lab.domain.models import FaultSpec
from agent_retry_lab.simulation.oracle import TargetTool


@dataclass(slots=True)
class FaultInjectionRecord:
    """Audit note capturing what fault the proxy injected on a specific call."""

    call_number: int
    session_id: str
    fault_type: FaultType
    phase: FaultPhase
    target_executed: bool
    message: str


@dataclass(slots=True)
class FaultSchedule:
    """Deterministic or probabilistic fault rules evaluated per tool call.

    ``attempt_faults`` maps 1-based call numbers to an explicit ``FaultSpec``.
    When no explicit rule matches, ``random_faults`` may trigger using the
    seeded PRNG and ``fault_rate``.
    """

    attempt_faults: dict[int, FaultSpec] = field(default_factory=dict)
    random_faults: list[FaultSpec] = field(default_factory=list)
    fault_rate: float = 0.0
    seed: int = 42
    allow_corruption_passthrough: bool = False


class SeededFaultProxy:
    """Proxy simulating pre-execution, post-commit, and post-corruption faults."""

    def __init__(
        self,
        target: TargetTool,
        schedule: FaultSchedule | None = None,
        *,
        clock: Clock | None = None,
        on_post_commit_hook: Callable[[int], None] | None = None,
    ) -> None:
        self._target = target
        self._schedule = schedule or FaultSchedule()
        self._clock: Clock = clock or SystemClock()
        self._rng = random.Random(self._schedule.seed)
        self._on_post_commit_hook = on_post_commit_hook
        self.call_count = 0
        self.target_execution_count = 0
        self.injected_faults: list[FaultInjectionRecord] = []

    @property
    def name(self) -> str:
        return self._target.name

    @property
    def supports_server_idempotency(self) -> bool:
        return self._target.supports_server_idempotency

    @property
    def supports_status_lookup(self) -> bool:
        return self._target.supports_status_lookup

    def _select_fault(self, call_number: int) -> FaultSpec | None:
        if call_number in self._schedule.attempt_faults:
            return self._schedule.attempt_faults[call_number]
        if (
            self._schedule.random_faults
            and self._schedule.fault_rate > 0.0
            and self._rng.random() < self._schedule.fault_rate
        ):
            return self._rng.choice(self._schedule.random_faults)
        return None

    def _record(
        self,
        *,
        call_number: int,
        session_id: str,
        spec: FaultSpec,
        target_executed: bool,
    ) -> None:
        self.injected_faults.append(
            FaultInjectionRecord(
                call_number=call_number,
                session_id=session_id,
                fault_type=spec.fault_type,
                phase=spec.phase,
                target_executed=target_executed,
                message=spec.message,
            )
        )

    def _raise_pre_execution(self, spec: FaultSpec) -> None:
        if spec.fault_type in {
            FaultType.TIMEOUT,
            FaultType.NETWORK_ERROR,
            FaultType.SERVICE_UNAVAILABLE,
            FaultType.PARTIAL_FAILURE,
        }:
            raise TransientToolError(
                spec.message,
                fault_type=spec.fault_type,
                phase=FaultPhase.PRE_EXECUTION,
            )
        if spec.fault_type == FaultType.VALIDATION_ERROR:
            raise ValidationFaultError(
                spec.message,
                fault_type=spec.fault_type,
                phase=FaultPhase.PRE_EXECUTION,
            )
        raise FatalToolError(
            spec.message,
            fault_type=spec.fault_type,
            phase=FaultPhase.PRE_EXECUTION,
        )

    def _raise_post_commit(self, spec: FaultSpec) -> None:
        if spec.fault_type == FaultType.WORKER_CRASH:
            raise WorkerCrashError(
                spec.message,
                fault_type=spec.fault_type,
                phase=FaultPhase.POST_COMMIT,
            )
        if spec.fault_type == FaultType.INTERRUPTED:
            raise InterruptedExecutionError(
                spec.message,
                fault_type=spec.fault_type,
                phase=FaultPhase.POST_COMMIT,
            )
        raise LostResponseError(
            spec.message,
            fault_type=spec.fault_type,
            phase=FaultPhase.POST_COMMIT,
        )

    def _corrupt_receipt(self, receipt: dict[str, Any], mode: str) -> dict[str, Any]:
        corrupted = dict(receipt)
        if mode == "drop_status":
            corrupted.pop("status", None)
        elif mode == "drop_filename":
            corrupted.pop("filename", None)
        elif mode == "truncate_filename":
            name = str(corrupted.get("filename", ""))
            corrupted["filename"] = name[:1] if name else ""
        elif mode == "bad_status":
            corrupted["status"] = "partial_unknown"
        elif mode == "negative_size":
            corrupted["size_bytes"] = -1
        else:
            corrupted.pop("content_sha256", None)
        return corrupted

    async def execute(
        self,
        *,
        session_id: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        self.call_count += 1
        call_number = self.call_count
        spec = self._select_fault(call_number)

        if spec is not None and spec.delay_seconds > 0:
            await self._clock.sleep(spec.delay_seconds)

        if spec is not None and spec.phase == FaultPhase.PRE_EXECUTION:
            if spec.fault_type == FaultType.DELAYED_RESPONSE:
                # Delay already applied above; allow call through.
                self._record(
                    call_number=call_number,
                    session_id=session_id,
                    spec=spec,
                    target_executed=True,
                )
            else:
                self._record(
                    call_number=call_number,
                    session_id=session_id,
                    spec=spec,
                    target_executed=False,
                )
                self._raise_pre_execution(spec)

        receipt = await self._target.execute(
            session_id=session_id,
            payload=payload,
            idempotency_key=idempotency_key,
        )
        self.target_execution_count += 1

        if self._on_post_commit_hook is not None:
            self._on_post_commit_hook(call_number)

        if spec is None:
            return receipt

        if spec.phase == FaultPhase.POST_COMMIT:
            self._record(
                call_number=call_number,
                session_id=session_id,
                spec=spec,
                target_executed=True,
            )
            self._raise_post_commit(spec)

        if spec.phase == FaultPhase.POST_CORRUPTION:
            self._record(
                call_number=call_number,
                session_id=session_id,
                spec=spec,
                target_executed=True,
            )
            corrupted = self._corrupt_receipt(receipt, spec.corruption_mode)
            if self._schedule.allow_corruption_passthrough:
                return corrupted
            raise CorruptedPayloadError(
                f"{spec.message} (mode={spec.corruption_mode})",
                fault_type=FaultType.CORRUPTED_PAYLOAD,
                phase=FaultPhase.POST_CORRUPTION,
            )

        return receipt

    async def lookup_status(self, *, idempotency_key: str) -> dict[str, Any] | None:
        return await self._target.lookup_status(idempotency_key=idempotency_key)
