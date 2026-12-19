"""CI regression gate comparing measured benchmark runs against thresholds."""

from dataclasses import dataclass, field
from pathlib import Path

from agent_retry_lab.benchmarks.metrics import BenchmarkReport
from agent_retry_lab.benchmarks.reporters import compare_reports
from agent_retry_lab.benchmarks.runner import run_benchmark
from agent_retry_lab.domain.enums import StrategyName


@dataclass(frozen=True, slots=True)
class GateThresholds:
    """Configurable pass/fail criteria for deterministic CI reliability gates."""

    target_strategy: str = StrategyName.IDEMPOTENCY_RECOVERY.value
    max_duplicate_rate: float = 0.0
    min_recovery_rate: float = 1.0
    max_missing_rate: float = 0.0
    max_incorrect_success_rate: float = 0.0


@dataclass(frozen=True, slots=True)
class GateOutcome:
    """Structured result emitted by the reliability gate."""

    passed: bool
    report: BenchmarkReport
    violations: list[str] = field(default_factory=list)
    summary_markdown: str = ""


def evaluate_gate(
    report: BenchmarkReport,
    *,
    thresholds: GateThresholds | None = None,
    baseline: BenchmarkReport | None = None,
) -> GateOutcome:
    """Evaluate a benchmark report against configured thresholds and baseline."""
    active = thresholds or GateThresholds()
    violations: list[str] = []
    summaries = {s.strategy: s for s in report.summaries}
    target = summaries.get(active.target_strategy)

    if target is None:
        violations.append(
            f"Target strategy '{active.target_strategy}' not found in report."
        )
    else:
        if target.duplicate_operation_rate > active.max_duplicate_rate:
            violations.append(
                f"Duplicate rate {target.duplicate_operation_rate:.2%} exceeds "
                f"threshold {active.max_duplicate_rate:.2%}."
            )
        if target.successful_recovery_rate < active.min_recovery_rate:
            violations.append(
                f"Recovery rate {target.successful_recovery_rate:.2%} is below "
                f"threshold {active.min_recovery_rate:.2%}."
            )
        if target.missing_operation_rate > active.max_missing_rate:
            violations.append(
                f"Missing operation rate {target.missing_operation_rate:.2%} exceeds "
                f"threshold {active.max_missing_rate:.2%}."
            )
        if target.incorrect_success_claim_rate > active.max_incorrect_success_rate:
            violations.append(
                f"False success rate {target.incorrect_success_claim_rate:.2%} exceeds "
                f"threshold {active.max_incorrect_success_rate:.2%}."
            )

    if baseline is not None:
        diff = compare_reports(baseline, report, target_strategy=active.target_strategy)
        violations.extend(str(item) for item in diff.get("regressions", []))

    status_text = "PASS" if not violations else "FAIL"
    lines = [
        f"## Agent Retry Lab Reliability Gate: **{status_text}**",
        "",
        f"- **Target strategy:** `{active.target_strategy}`",
        f"- **Seed:** `{report.seed}`",
        f"- **Scenarios:** `{len(report.scenarios)}`",
        "",
        "| Strategy | Recovery | Duplicates | Missing | False Success | Human Review |",
        "| :--- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in report.summaries:
        lines.append(
            f"| `{s.strategy}` | {s.successful_recovery_rate:.1%} | "
            f"{s.duplicate_operation_rate:.1%} | {s.missing_operation_rate:.1%} | "
            f"{s.incorrect_success_claim_rate:.1%} | {s.human_intervention_rate:.1%} |"
        )
    if violations:
        lines.extend(["", "### Violations", ""])
        lines.extend(f"- {v}" for v in violations)

    return GateOutcome(
        passed=not violations,
        report=report,
        violations=violations,
        summary_markdown="\n".join(lines) + "\n",
    )


async def run_ci_gate(
    *,
    baseline_path: Path | None = None,
    seed: int = 42,
    thresholds: GateThresholds | None = None,
) -> GateOutcome:
    """Run the deterministic benchmark suite and evaluate CI thresholds."""
    report = await run_benchmark(seed=seed)
    baseline: BenchmarkReport | None = None
    if baseline_path is not None and baseline_path.exists():
        baseline = BenchmarkReport.model_validate_json(
            baseline_path.read_text(encoding="utf-8")
        )
    return evaluate_gate(report, thresholds=thresholds, baseline=baseline)
