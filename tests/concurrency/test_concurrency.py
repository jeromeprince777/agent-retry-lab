"""Concurrency tests ensuring races never duplicate committed side effects."""

import asyncio
import os
from pathlib import Path

import pytest

from agent_retry_lab.domain import (
    FakeClock,
    OperationIdentity,
    OutcomeStatus,
    ToolCallRequest,
)
from agent_retry_lab.idempotency import IdempotencyGuard
from agent_retry_lab.simulation import SqliteTargetOracle, default_attachment_payload
from agent_retry_lab.storage import SqlExecutionLedger

pytestmark = [pytest.mark.concurrency, pytest.mark.integration]


async def test_concurrent_duplicate_calls_write_exactly_once(tmp_path: Path) -> None:
    oracle = SqliteTargetOracle(tmp_path / "oracle.db", supports_status_lookup=True)
    db_url = (
        os.getenv("TEST_DATABASE_URL")
        or f"sqlite:///{(tmp_path / 'ledger.db').as_posix()}"
    )
    ledger = SqlExecutionLedger(db_url)
    try:
        guard = IdempotencyGuard(ledger, oracle, clock=FakeClock())
        req = ToolCallRequest(
            identity=OperationIdentity(
                session_id="sess-race",
                step_id="step-1",
                tool_call_id="race-call-1",
                tool_name="attach_file",
                scope=tmp_path.name,
            ),
            payload=default_attachment_payload(filename="race.pdf"),
        )
        results = await asyncio.gather(*[guard.execute_once(req) for _ in range(10)])
        assert all(r.status == OutcomeStatus.SUCCEEDED for r in results)
        assert sum(r.tool_calls_sent for r in results) == 1
        assert oracle.count_attachments(session_id="sess-race") == 1
    finally:
        ledger.dispose()


async def test_separate_guard_instances_race_safely(tmp_path: Path) -> None:
    oracle = SqliteTargetOracle(tmp_path / "oracle2.db", supports_status_lookup=True)
    db_url = (
        os.getenv("TEST_DATABASE_URL")
        or f"sqlite:///{(tmp_path / 'ledger2.db').as_posix()}"
    )
    ledger_a = SqlExecutionLedger(db_url)
    ledger_b = SqlExecutionLedger(db_url)
    try:
        guard_a = IdempotencyGuard(ledger_a, oracle, clock=FakeClock())
        guard_b = IdempotencyGuard(ledger_b, oracle, clock=FakeClock())
        req = ToolCallRequest(
            identity=OperationIdentity(
                session_id="sess-two-guards",
                step_id="step-1",
                tool_call_id="shared-call-1",
                tool_name="attach_file",
                scope=f"{tmp_path.name}_two",
            ),
            payload=default_attachment_payload(filename="shared.pdf"),
        )
        results = await asyncio.gather(
            guard_a.execute_once(req),
            guard_b.execute_once(req),
        )
        # Exactly one side effect ever commits across competing guards.
        assert oracle.count_attachments(session_id="sess-two-guards") == 1
        assert sum(r.tool_calls_sent for r in results) == 1
    finally:
        ledger_a.dispose()
        ledger_b.dispose()
