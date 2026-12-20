"""Unit tests covering SeededFaultProxy fault modes and ledger edge cases."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_retry_lab.domain import (
    CorruptedPayloadError,
    FakeClock,
    FatalToolError,
    FaultPhase,
    FaultSpec,
    FaultType,
    InterruptedExecutionError,
    LedgerStatus,
    LostResponseError,
    TransientToolError,
    WorkerCrashError,
)
from agent_retry_lab.simulation import (
    FaultSchedule,
    SeededFaultProxy,
    SqliteTargetOracle,
    default_attachment_payload,
    get_scenario,
)
from agent_retry_lab.storage import SqlExecutionLedger


async def test_fault_proxy_covers_pre_post_and_random_modes(tmp_path: Path) -> None:
    oracle = SqliteTargetOracle(tmp_path / "oracle.db")
    hook_calls: list[int] = []
    schedule = FaultSchedule(
        attempt_faults={
            1: FaultSpec(
                fault_type=FaultType.NETWORK_ERROR,
                phase=FaultPhase.PRE_EXECUTION,
                message="dns fail",
            ),
            2: FaultSpec(
                fault_type=FaultType.DUPLICATE_REQUEST,
                phase=FaultPhase.PRE_EXECUTION,
                message="fatal pre-exec",
            ),
            3: FaultSpec(
                fault_type=FaultType.INTERRUPTED,
                phase=FaultPhase.POST_COMMIT,
                message="interrupted after write",
            ),
            4: FaultSpec(
                fault_type=FaultType.WORKER_CRASH,
                phase=FaultPhase.POST_COMMIT,
                message="worker crash after write",
            ),
            5: FaultSpec(
                fault_type=FaultType.LOST_RESPONSE,
                phase=FaultPhase.POST_COMMIT,
                message="dropped after write",
            ),
            6: FaultSpec(
                fault_type=FaultType.CORRUPTED_PAYLOAD,
                phase=FaultPhase.POST_CORRUPTION,
                corruption_mode="truncate_filename",
            ),
        },
        seed=99,
        allow_corruption_passthrough=False,
    )
    proxy = SeededFaultProxy(
        oracle,
        schedule,
        clock=FakeClock(),
        on_post_commit_hook=hook_calls.append,
    )
    assert proxy.name == "attach_file"
    assert proxy.supports_server_idempotency is False
    assert proxy.supports_status_lookup is True
    payload = default_attachment_payload(filename="report.pdf")

    with pytest.raises(TransientToolError):
        await proxy.execute(session_id="s1", payload=payload)
    with pytest.raises(FatalToolError):
        await proxy.execute(session_id="s1", payload=payload)
    with pytest.raises(InterruptedExecutionError):
        await proxy.execute(session_id="s1", payload=payload)
    with pytest.raises(WorkerCrashError):
        await proxy.execute(session_id="s1", payload=payload)
    with pytest.raises(LostResponseError):
        await proxy.execute(session_id="s1", payload=payload)
    with pytest.raises(CorruptedPayloadError, match="truncate_filename"):
        await proxy.execute(session_id="s1", payload=payload)

    assert hook_calls == [3, 4, 5, 6]
    assert oracle.count_attachments(session_id="s1") == 4


async def test_fault_proxy_corruption_modes_and_seeded_random_faults(
    tmp_path: Path,
) -> None:
    oracle = SqliteTargetOracle(tmp_path / "oracle_c.db")
    payload = default_attachment_payload(filename="invoice.pdf")

    checks: list[tuple[str, Callable[[dict[str, Any]], bool]]] = [
        ("drop_status", lambda r: "status" not in r),
        ("drop_filename", lambda r: "filename" not in r),
        ("truncate_filename", lambda r: r["filename"] == "i"),
        ("bad_status", lambda r: r["status"] == "partial_unknown"),
        ("negative_size", lambda r: r["size_bytes"] == -1),
        ("other_mode", lambda r: "content_sha256" not in r),
    ]
    for mode, check in checks:
        proxy = SeededFaultProxy(
            oracle,
            FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.CORRUPTED_PAYLOAD,
                        phase=FaultPhase.POST_CORRUPTION,
                        corruption_mode=mode,
                    )
                },
                allow_corruption_passthrough=True,
            ),
            clock=FakeClock(),
        )
        res = await proxy.execute(session_id="sc", payload=payload)
        assert check(res), f"mode {mode} produced {res}"

    rand_proxy = SeededFaultProxy(
        oracle,
        FaultSchedule(
            random_faults=[
                FaultSpec(
                    fault_type=FaultType.TIMEOUT,
                    phase=FaultPhase.PRE_EXECUTION,
                )
            ],
            fault_rate=1.0,
            seed=7,
        ),
        clock=FakeClock(),
    )
    with pytest.raises(TransientToolError):
        await rand_proxy.execute(session_id="sr", payload=payload)


def test_scenario_lookup_and_ledger_error_paths(tmp_path: Path) -> None:
    with pytest.raises(KeyError, match="Unknown scenario_id"):
        get_scenario("does_not_exist")

    oracle = SqliteTargetOracle(tmp_path / "clear.db")
    oracle.clear()
    assert oracle.count_attachments() == 0

    ledger = SqlExecutionLedger(f"sqlite:///{(tmp_path / 'l.db').as_posix()}")
    try:
        with pytest.raises(KeyError, match="Unknown operation_id"):
            ledger.mark_completed(operation_id="missing-op", receipt={})
        with pytest.raises(KeyError, match="Unknown operation_id"):
            ledger.mark_status(
                operation_id="missing-op", status=LedgerStatus.FAILED_FATAL
            )

        ledger.save_experiment(
            experiment_id="exp-update",
            name="v1",
            seed=42,
            report={"v": 1},
            has_regressions=False,
        )
        ledger.save_experiment(
            experiment_id="exp-update",
            name="v2",
            seed=42,
            report={"v": 2},
            has_regressions=True,
        )
        exp = ledger.get_experiment("exp-update")
        assert exp is not None
        assert exp["report"] == {"v": 2}
        assert exp["has_regressions"] is True
        assert ledger.get_by_key(scope="default", idempotency_key="nope") is None
        assert ledger.get_operation("missing-op") is None
    finally:
        ledger.dispose()
