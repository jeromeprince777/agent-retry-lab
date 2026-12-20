"""Deterministic benchmark runner measuring real oracle side-effect counts."""

import asyncio
import math
import platform
import tempfile
import time
import tracemalloc
import uuid
from pathlib import Path

from pydantic import ValidationError

from agent_retry_lab import __version__
from agent_retry_lab.agents.runtime import (
    AgentTask,
    BoundedAgent,
    DeterministicMockPlanner,
)
from agent_retry_lab.benchmarks.metrics import (
    BenchmarkReport,
    ScenarioResult,
    StrategySummary,
)
from agent_retry_lab.domain.clock import FakeClock
from agent_retry_lab.domain.enums import OutcomeStatus, RecoveryDecision, StrategyName
from agent_retry_lab.domain.models import (
    OperationIdentity,
    ToolCallRequest,
    ToolCallResult,
)
from agent_retry_lab.idempotency.guard import validate_receipt
from agent_retry_lab.retry.policy import RetryPolicy
from agent_retry_lab.retry.strategies import execute_with_strategy
from agent_retry_lab.simulation.faults import SeededFaultProxy
from agent_retry_lab.simulation.oracle import SqliteTargetOracle
from agent_retry_lab.simulation.scenarios import (
    ScenarioDefinition,
    build_scenarios,
    default_attachment_payload,
)
from agent_retry_lab.storage.ledger import SqlExecutionLedger

DEFAULT_STRATEGIES: tuple[StrategyName, ...] = (
    StrategyName.NAIVE_RETRY,
    StrategyName.FIXED_RETRY,
    StrategyName.EXPONENTIAL_BACKOFF,
    StrategyName.IDEMPOTENCY_RECOVERY,
    StrategyName.AGENT_ASSISTED_RECOVERY,
)


def _has_invalid_claimed_receipt(
    tool_name: str,
    results: list[ToolCallResult],
) -> bool:
    """Independently verify that claimed-success responses match the tool schema."""
    for res in results:
        if not res.claimed_success:
            continue
        if res.receipt is None:
            return True
        try:
            validate_receipt(tool_name, res.receipt)
        except ValidationError:
            return True
    return False


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[rank], 3)


def _build_requests(
    session_id: str,
    scenario: ScenarioDefinition,
) -> tuple[list[ToolCallRequest], int]:
    payload = default_attachment_payload()
    if scenario.logical_calls == 0:
        req = ToolCallRequest(
            identity=OperationIdentity(
                session_id=session_id,
                step_id="step-1",
                tool_call_id="call-invalid-1",
                tool_name="attach_file",
            ),
            payload=payload,
            expected_side_effects=0,
        )
        return [req], 0
    if scenario.identical_content_distinct_calls:
        reqs = [
            ToolCallRequest(
                identity=OperationIdentity(
                    session_id=session_id,
                    step_id="step-1",
                    tool_call_id=f"call-intentional-{idx}",
                    tool_name="attach_file",
                ),
                payload=payload,
                expected_side_effects=1,
            )
            for idx in range(1, scenario.logical_calls + 1)
        ]
        return reqs, scenario.logical_calls
    req = ToolCallRequest(
        identity=OperationIdentity(
            session_id=session_id,
            step_id="step-1",
            tool_call_id="call-1",
            tool_name="attach_file",
        ),
        payload=payload,
        expected_side_effects=1,
    )
    return [req], 1


async def run_single_scenario(
    *,
    scenario: ScenarioDefinition,
    strategy: StrategyName,
    work_dir: Path,
    policy: RetryPolicy | None = None,
) -> ScenarioResult:
    """Execute one scenario against fresh isolated ledger + oracle SQLite DBs."""
    run_tag = f"{strategy.value}_{scenario.scenario_id}_{uuid.uuid4().hex[:8]}"
    oracle_path = work_dir / f"{run_tag}_oracle.db"
    ledger_path = work_dir / f"{run_tag}_ledger.db"
    session_id = f"sess-{run_tag}"
    active_policy = policy or RetryPolicy(
        max_attempts=3,
        base_delay_seconds=0.05,
        seed=scenario.schedule.seed,
    )

    clock = FakeClock()
    oracle = SqliteTargetOracle(
        oracle_path,
        supports_server_idempotency=scenario.supports_server_idempotency,
        supports_status_lookup=scenario.supports_status_lookup,
    )
    proxy = SeededFaultProxy(target=oracle, schedule=scenario.schedule, clock=clock)
    ledger = SqlExecutionLedger(f"sqlite:///{ledger_path.as_posix()}")

    try:
        requests, expected_effects = _build_requests(session_id, scenario)
        tracemalloc.start()
        wall_start = time.perf_counter()
        cpu_start = time.process_time()

        total_calls = 0
        total_attempts = 0
        claimed_any_success = False
        human_intervention = False
        final_status = OutcomeStatus.SUCCEEDED.value
        decision = RecoveryDecision.EXECUTE_FIRST_TIME.value
        error_message: str | None = None
        observed_results: list[ToolCallResult] = []

        if scenario.concurrent_duplicates > 1:
            dup_reqs = [requests[0] for _ in range(scenario.concurrent_duplicates)]
            results = await asyncio.gather(
                *[
                    execute_with_strategy(
                        strategy=strategy,
                        request=req,
                        target=proxy,
                        ledger=ledger,
                        clock=clock,
                        policy=active_policy,
                    )
                    for req in dup_reqs
                ]
            )
            observed_results = list(results)
            total_calls = sum(r.tool_calls_sent for r in results)
            total_attempts = sum(r.attempts for r in results)
            claimed_any_success = any(r.claimed_success for r in results)
            human_intervention = any(
                r.status == OutcomeStatus.HUMAN_REVIEW_REQUIRED for r in results
            )
            final_status = results[0].status.value
            decision = results[0].decision.value
            error_message = next(
                (r.error_message for r in results if r.error_message), None
            )
        elif scenario.restart_after_first_attempt:
            first = await execute_with_strategy(
                strategy=strategy,
                request=requests[0],
                target=proxy,
                ledger=ledger,
                clock=clock,
                policy=active_policy,
            )
            # Simulate process restart: dispose ledger and open fresh connection.
            ledger.dispose()
            ledger = SqlExecutionLedger(f"sqlite:///{ledger_path.as_posix()}")
            resumed = await execute_with_strategy(
                strategy=strategy,
                request=requests[0],
                target=proxy,
                ledger=ledger,
                clock=clock,
                policy=active_policy,
            )
            observed_results = [first, resumed]
            total_calls = first.tool_calls_sent + resumed.tool_calls_sent
            total_attempts = first.attempts + resumed.attempts
            claimed_any_success = resumed.claimed_success
            human_intervention = (
                first.status == OutcomeStatus.HUMAN_REVIEW_REQUIRED
                or resumed.status == OutcomeStatus.HUMAN_REVIEW_REQUIRED
            )
            final_status = resumed.status.value
            decision = resumed.decision.value
            error_message = resumed.error_message
        elif strategy == StrategyName.AGENT_ASSISTED_RECOVERY:
            agent = BoundedAgent(
                planner=DeterministicMockPlanner(),
                target=proxy,
                ledger=ledger,
                policy=active_policy,
                clock=clock,
            )
            report = await agent.run(
                AgentTask(
                    session_id=session_id,
                    description=scenario.title,
                    requests=requests,
                )
            )
            observed_results = list(report.results)
            total_calls = sum(r.tool_calls_sent for r in report.results)
            total_attempts = sum(r.attempts for r in report.results)
            claimed_any_success = any(r.claimed_success for r in report.results)
            human_intervention = report.status == "human_review_required"
            final_status = (
                report.results[-1].status.value if report.results else report.status
            )
            decision = (
                report.results[-1].decision.value
                if report.results
                else RecoveryDecision.ESCALATE_HUMAN_REVIEW.value
            )
            error_message = report.results[-1].error_message if report.results else None
        else:
            for req in requests:
                res = await execute_with_strategy(
                    strategy=strategy,
                    request=req,
                    target=proxy,
                    ledger=ledger,
                    clock=clock,
                    policy=active_policy,
                )
                observed_results.append(res)
                total_calls += res.tool_calls_sent
                total_attempts += res.attempts
                claimed_any_success = claimed_any_success or res.claimed_success
                if res.status == OutcomeStatus.HUMAN_REVIEW_REQUIRED:
                    human_intervention = True
                final_status = res.status.value
                decision = res.decision.value
                error_message = res.error_message

        wall_ms = (time.perf_counter() - wall_start) * 1000.0
        cpu_ms = (time.process_time() - cpu_start) * 1000.0
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        actual_effects = oracle.count_attachments(session_id=session_id)
        duplicate_effects = max(0, actual_effects - expected_effects)
        missing_effects = max(0, expected_effects - actual_effects)
        invalid_receipt = _has_invalid_claimed_receipt("attach_file", observed_results)
        incorrect_claim = (
            claimed_any_success
            and (duplicate_effects > 0 or missing_effects > 0 or invalid_receipt)
        ) or (expected_effects == 0 and claimed_any_success and actual_effects == 0)
        recovered = (
            duplicate_effects == 0 and missing_effects == 0 and not incorrect_claim
        )

        return ScenarioResult(
            scenario_id=scenario.scenario_id,
            strategy=strategy.value,
            expected_side_effects=expected_effects,
            actual_side_effects=actual_effects,
            duplicate_side_effects=duplicate_effects,
            missing_side_effects=missing_effects,
            incorrect_success_claim=incorrect_claim,
            recovered=recovered,
            human_intervention=human_intervention,
            tool_calls_sent=total_calls,
            attempts=total_attempts,
            final_status=final_status,
            decision=decision,
            latency_ms=round(wall_ms, 3),
            cpu_time_ms=round(cpu_ms, 3),
            peak_memory_kb=round(peak_bytes / 1024.0, 2),
            error_message=error_message,
        )
    finally:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
        ledger.dispose()


def _summarize(strategy: StrategyName, rows: list[ScenarioResult]) -> StrategySummary:
    count = len(rows)
    if count == 0:
        return StrategySummary(
            strategy=strategy.value,
            scenarios_run=0,
            duplicate_operation_rate=0.0,
            successful_recovery_rate=0.0,
            missing_operation_rate=0.0,
            incorrect_success_claim_rate=0.0,
            human_intervention_rate=0.0,
            mean_tool_calls=0.0,
            latency_p50_ms=0.0,
            latency_p95_ms=0.0,
            total_cpu_time_ms=0.0,
            max_peak_memory_kb=0.0,
            total_duplicates=0,
            total_missing=0,
        )
    latencies = [r.latency_ms for r in rows]
    return StrategySummary(
        strategy=strategy.value,
        scenarios_run=count,
        duplicate_operation_rate=round(
            sum(1 for r in rows if r.duplicate_side_effects > 0) / count, 4
        ),
        successful_recovery_rate=round(sum(1 for r in rows if r.recovered) / count, 4),
        missing_operation_rate=round(
            sum(1 for r in rows if r.missing_side_effects > 0) / count, 4
        ),
        incorrect_success_claim_rate=round(
            sum(1 for r in rows if r.incorrect_success_claim) / count, 4
        ),
        human_intervention_rate=round(
            sum(1 for r in rows if r.human_intervention) / count, 4
        ),
        mean_tool_calls=round(sum(r.tool_calls_sent for r in rows) / count, 3),
        latency_p50_ms=_percentile(latencies, 50.0),
        latency_p95_ms=_percentile(latencies, 95.0),
        total_cpu_time_ms=round(sum(r.cpu_time_ms for r in rows), 3),
        max_peak_memory_kb=round(max(r.peak_memory_kb for r in rows), 2),
        total_duplicates=sum(r.duplicate_side_effects for r in rows),
        total_missing=sum(r.missing_side_effects for r in rows),
    )


async def run_benchmark(
    *,
    strategies: list[StrategyName] | None = None,
    scenario_ids: list[str] | None = None,
    seed: int = 42,
    experiment_id: str | None = None,
) -> BenchmarkReport:
    """Execute the configured strategy x scenario matrix and return measured data."""
    active_strategies = strategies or list(DEFAULT_STRATEGIES)
    all_scenarios = build_scenarios(seed=seed)
    if scenario_ids:
        wanted = set(scenario_ids)
        selected = [s for s in all_scenarios if s.scenario_id in wanted]
        if not selected:
            raise ValueError(f"No matching scenarios for IDs: {scenario_ids}")
    else:
        selected = all_scenarios

    results: list[ScenarioResult] = []
    summaries: list[StrategySummary] = []

    with tempfile.TemporaryDirectory(prefix="agent_retry_lab_") as tmp:
        work_dir = Path(tmp)
        for strategy in active_strategies:
            strat_rows: list[ScenarioResult] = []
            for scenario in selected:
                row = await run_single_scenario(
                    scenario=scenario,
                    strategy=strategy,
                    work_dir=work_dir,
                )
                strat_rows.append(row)
                results.append(row)
            summaries.append(_summarize(strategy, strat_rows))

    return BenchmarkReport(
        experiment_id=experiment_id or f"exp-{seed}-{uuid.uuid4().hex[:8]}",
        package_version=__version__,
        python_version=platform.python_version(),
        seed=seed,
        scenarios=[s.scenario_id for s in selected],
        summaries=summaries,
        results=results,
    )
