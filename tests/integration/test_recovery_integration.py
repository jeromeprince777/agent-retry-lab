"""Integration tests proving the duplicate-attachment failure and safe recovery."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_retry_lab.agents import (
    BoundedAgent,
    DeterministicMockPlanner,
    PermissionPolicy,
    build_parallel_interrupt_task,
)
from agent_retry_lab.benchmarks import run_single_scenario
from agent_retry_lab.domain import (
    FakeClock,
    FaultPhase,
    FaultSpec,
    FaultType,
    LostResponseError,
    OperationIdentity,
    OutcomeStatus,
    RecoveryDecision,
    StrategyName,
    ToolCallRequest,
)
from agent_retry_lab.idempotency import IdempotencyGuard
from agent_retry_lab.retry import execute_with_strategy
from agent_retry_lab.simulation import (
    FaultSchedule,
    SeededFaultProxy,
    SqliteTargetOracle,
    default_attachment_payload,
    get_scenario,
)
from agent_retry_lab.storage import SqlExecutionLedger

pytestmark = pytest.mark.integration


def _make_ledger_url(tmp_path: Path, name: str = "ledger.db") -> str:
    return os.getenv("TEST_DATABASE_URL") or f"sqlite:///{(tmp_path / name).as_posix()}"


async def test_repro_lost_response_duplicate_attachment(tmp_path: Path) -> None:
    """Reproduces coder/coder#27646: naive retry writes 2 rows for 1 logical call."""
    scenario = get_scenario("attach_file_lost_response", seed=42)

    naive = await run_single_scenario(
        scenario=scenario,
        strategy=StrategyName.NAIVE_RETRY,
        work_dir=tmp_path,
    )
    assert naive.expected_side_effects == 1
    assert naive.actual_side_effects == 2
    assert naive.duplicate_side_effects == 1
    assert naive.incorrect_success_claim is True

    safe = await run_single_scenario(
        scenario=scenario,
        strategy=StrategyName.IDEMPOTENCY_RECOVERY,
        work_dir=tmp_path,
    )
    assert safe.expected_side_effects == 1
    assert safe.actual_side_effects == 1
    assert safe.duplicate_side_effects == 0
    assert safe.incorrect_success_claim is False
    assert safe.recovered is True
    assert safe.decision == RecoveryDecision.LOOKUP_STATUS.value


async def test_idempotency_guard_replay_conflict_and_intentional_duplicate(
    tmp_path: Path,
) -> None:
    oracle = SqliteTargetOracle(tmp_path / "oracle.db", supports_status_lookup=True)
    ledger = SqlExecutionLedger(_make_ledger_url(tmp_path))
    try:
        guard = IdempotencyGuard(ledger, oracle, clock=FakeClock())
        payload = default_attachment_payload(filename="notes.txt")
        req1 = ToolCallRequest(
            identity=OperationIdentity(
                session_id="sess-idem",
                step_id="step-1",
                tool_call_id="call-1",
                tool_name="attach_file",
                scope=tmp_path.name,
            ),
            payload=payload,
        )
        first = await guard.execute_once(req1)
        assert first.status == OutcomeStatus.SUCCEEDED
        assert first.tool_calls_sent == 1

        # Retry of same logical call returns cached receipt without touching target.
        replay = await guard.execute_once(req1)
        assert replay.status == OutcomeStatus.SUCCEEDED
        assert replay.replayed_from_cache is True
        assert replay.tool_calls_sent == 0
        assert replay.receipt == first.receipt
        assert oracle.count_attachments(session_id="sess-idem") == 1

        # Same key with mutated payload must be rejected as conflict.
        mutated = ToolCallRequest(
            identity=req1.identity,
            payload=default_attachment_payload(filename="DIFFERENT.txt"),
        )
        conflict = await guard.execute_once(mutated)
        assert conflict.status == OutcomeStatus.CONFLICT
        assert conflict.decision == RecoveryDecision.REJECT_CONFLICT
        assert oracle.count_attachments(session_id="sess-idem") == 1

        # Intentional duplicate with identical content but new tool_call_id executes.
        req2 = ToolCallRequest(
            identity=OperationIdentity(
                session_id="sess-idem",
                step_id="step-1",
                tool_call_id="call-2",
                tool_name="attach_file",
                scope=tmp_path.name,
            ),
            payload=payload,
        )
        second = await guard.execute_once(req2)
        assert second.status == OutcomeStatus.SUCCEEDED
        assert second.replayed_from_cache is False
        assert oracle.count_attachments(session_id="sess-idem") == 2
    finally:
        ledger.dispose()


async def test_no_lookup_api_escalates_to_human_review_without_duplicate(
    tmp_path: Path,
) -> None:
    scenario = get_scenario("attach_file_no_lookup_api", seed=42)
    res = await run_single_scenario(
        scenario=scenario,
        strategy=StrategyName.IDEMPOTENCY_RECOVERY,
        work_dir=tmp_path,
    )
    assert res.actual_side_effects == 1
    assert res.duplicate_side_effects == 0
    assert res.human_intervention is True
    assert res.final_status == OutcomeStatus.HUMAN_REVIEW_REQUIRED.value


async def test_parallel_interrupt_partial_resume_avoids_sibling_rerun(
    tmp_path: Path,
) -> None:
    """Mirrors langgraph#9106: resuming branch B must not re-run branch A."""
    oracle = SqliteTargetOracle(tmp_path / "oracle.db", supports_status_lookup=True)
    ledger = SqlExecutionLedger(f"sqlite:///{(tmp_path / 'ledger.db').as_posix()}")
    try:
        perms = PermissionPolicy(
            allowed_tools=frozenset({"attach_file"}),
            approval_required_tools=frozenset({"attach_file"}),
        )
        agent = BoundedAgent(
            planner=DeterministicMockPlanner(),
            target=oracle,
            ledger=ledger,
            permissions=perms,
            clock=FakeClock(),
        )
        payload_a = default_attachment_payload(filename="a.txt", content=b"alpha")
        payload_b = default_attachment_payload(filename="b.txt", content=b"beta")

        # Initial pause: nothing approved yet.
        r0 = await agent.run(
            build_parallel_interrupt_task(
                session_id="sess-parallel",
                payload_a=payload_a,
                payload_b=payload_b,
                approved_call_ids=frozenset(),
            )
        )
        assert r0.status == "awaiting_approval"
        assert set(r0.pending_approvals) == {"approve-a", "approve-b"}
        assert oracle.count_attachments(session_id="sess-parallel") == 0

        # Resume approval A only.
        r1 = await agent.run(
            build_parallel_interrupt_task(
                session_id="sess-parallel",
                payload_a=payload_a,
                payload_b=payload_b,
                approved_call_ids=frozenset({"approve-a"}),
            )
        )
        assert r1.status == "awaiting_approval"
        assert r1.pending_approvals == ["approve-b"]
        assert oracle.count_attachments(session_id="sess-parallel") == 1

        # Resume approval B in a fresh agent instance — A must NOT execute again.
        ledger.dispose()
        ledger = SqlExecutionLedger(f"sqlite:///{(tmp_path / 'ledger.db').as_posix()}")
        fresh_agent = BoundedAgent(
            planner=DeterministicMockPlanner(),
            target=oracle,
            ledger=ledger,
            permissions=perms,
            clock=FakeClock(),
        )
        r2 = await fresh_agent.run(
            build_parallel_interrupt_task(
                session_id="sess-parallel",
                payload_a=payload_a,
                payload_b=payload_b,
                approved_call_ids=frozenset({"approve-a", "approve-b"}),
            )
        )
        assert r2.status == "completed"
        assert oracle.count_attachments(session_id="sess-parallel") == 2
        filenames = [
            row.filename for row in oracle.list_attachments(session_id="sess-parallel")
        ]
        assert filenames == ["a.txt", "b.txt"]
    finally:
        ledger.dispose()


async def test_corrupted_response_is_caught_and_reconciled(tmp_path: Path) -> None:
    oracle = SqliteTargetOracle(tmp_path / "oracle.db", supports_status_lookup=True)
    proxy = SeededFaultProxy(
        oracle,
        FaultSchedule(
            attempt_faults={
                1: FaultSpec(
                    fault_type=FaultType.CORRUPTED_PAYLOAD,
                    phase=FaultPhase.POST_CORRUPTION,
                    corruption_mode="drop_status",
                )
            },
            allow_corruption_passthrough=True,
        ),
        clock=FakeClock(),
    )
    ledger = SqlExecutionLedger(f"sqlite:///{(tmp_path / 'ledger.db').as_posix()}")
    try:
        req = ToolCallRequest(
            identity=OperationIdentity(
                session_id="sess-corrupt",
                step_id="step-1",
                tool_call_id="c1",
                tool_name="attach_file",
            ),
            payload=default_attachment_payload(),
        )
        res = await execute_with_strategy(
            strategy=StrategyName.IDEMPOTENCY_RECOVERY,
            request=req,
            target=proxy,
            ledger=ledger,
            clock=FakeClock(),
        )
        assert res.status == OutcomeStatus.SUCCEEDED
        assert res.decision == RecoveryDecision.LOOKUP_STATUS
        assert oracle.count_attachments(session_id="sess-corrupt") == 1
    finally:
        ledger.dispose()


def test_fresh_subprocess_restart_replays_cached_receipt(tmp_path: Path) -> None:
    oracle_db = tmp_path / "restart_oracle.db"
    ledger_db = tmp_path / "restart_ledger.db"
    script = f"""
import asyncio
from agent_retry_lab.domain import FakeClock, OperationIdentity, ToolCallRequest
from agent_retry_lab.idempotency import IdempotencyGuard
from agent_retry_lab.simulation import SqliteTargetOracle, default_attachment_payload
from agent_retry_lab.storage import SqlExecutionLedger

async def run():
    oracle = SqliteTargetOracle({str(oracle_db)!r})
    ledger = SqlExecutionLedger({f"sqlite:///{ledger_db.as_posix()}"!r})
    guard = IdempotencyGuard(ledger, oracle, clock=FakeClock())
    req = ToolCallRequest(
        identity=OperationIdentity(
            session_id="sess-proc",
            step_id="step-1",
            tool_call_id="call-proc-1",
            tool_name="attach_file",
        ),
        payload=default_attachment_payload(),
    )
    res = await guard.execute_once(req)
    print(f"{{res.status.value}}|{{int(res.replayed_from_cache)}}|{{oracle.count_attachments(session_id='sess-proc')}}")
    ledger.dispose()

asyncio.run(run())
"""
    p1 = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    )
    p2 = subprocess.run(
        [sys.executable, "-c", script], check=True, capture_output=True, text=True
    )
    assert p1.stdout.strip() == "succeeded|0|1"
    assert p2.stdout.strip() == "succeeded|1|1"


async def test_guard_evicts_idle_locks_and_handles_lookup_exception(
    tmp_path: Path,
) -> None:
    class FailingLookupTarget:
        name = "attach_file"
        supports_server_idempotency = False
        supports_status_lookup = True

        async def execute(
            self,
            *,
            session_id: str,
            payload: dict[str, object],
            idempotency_key: str | None = None,
        ) -> dict[str, object]:
            _ = (session_id, payload, idempotency_key)
            raise LostResponseError(
                "dropped after commit",
                fault_type=FaultType.LOST_RESPONSE,
                phase=FaultPhase.POST_COMMIT,
            )

        async def lookup_status(
            self, *, idempotency_key: str
        ) -> dict[str, object] | None:
            _ = idempotency_key
            raise RuntimeError("status endpoint unavailable")

    ledger = SqlExecutionLedger(f"sqlite:///{(tmp_path / 'lookup_err.db').as_posix()}")
    try:
        guard = IdempotencyGuard(ledger, FailingLookupTarget(), clock=FakeClock())
        req = ToolCallRequest(
            identity=OperationIdentity(
                session_id="sess-lookup-err",
                step_id="step-1",
                tool_call_id="c1",
                tool_name="attach_file",
            ),
            payload=default_attachment_payload(),
        )
        res = await guard.execute_once(req)
        assert res.status == OutcomeStatus.HUMAN_REVIEW_REQUIRED
        assert res.decision == RecoveryDecision.ESCALATE_HUMAN_REVIEW
        assert "status endpoint unavailable" in (res.error_message or "")
        assert guard._inflight_locks == {}
    finally:
        ledger.dispose()
