"""Deterministic JSON, CSV, and Markdown report formatters plus baseline diffing."""

import csv
import io
import json
from pathlib import Path
from typing import Any

from agent_retry_lab.benchmarks.metrics import BenchmarkReport


def format_json(report: BenchmarkReport) -> str:
    return json.dumps(report.model_dump(), indent=2, sort_keys=True) + "\n"


def format_csv(report: BenchmarkReport) -> str:
    buf = io.StringIO()
    fieldnames = [
        "scenario_id",
        "strategy",
        "expected_side_effects",
        "actual_side_effects",
        "duplicate_side_effects",
        "missing_side_effects",
        "incorrect_success_claim",
        "recovered",
        "human_intervention",
        "tool_calls_sent",
        "attempts",
        "final_status",
        "decision",
        "latency_ms",
        "cpu_time_ms",
        "peak_memory_kb",
        "error_message",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in report.results:
        writer.writerow(row.model_dump())
    return buf.getvalue()


def format_markdown(report: BenchmarkReport) -> str:
    lines = [
        f"# Agent Retry Lab Benchmark Report (`{report.experiment_id}`)",
        "",
        f"- **Package version:** `{report.package_version}`",
        f"- **Python:** `{report.python_version}`",
        f"- **Seed:** `{report.seed}`",
        f"- **Scenarios:** `{len(report.scenarios)}`",
        f"- **Generated (UTC):** `{report.generated_at}`",
        "",
        "## Strategy Summary",
        "",
        "| Strategy | Recovery | Duplicate Rate | Missing Rate "
        "| False Success | Human Review | Avg Tool Calls | p50 ms | p95 ms |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in report.summaries:
        lines.append(
            f"| `{s.strategy}` | {s.successful_recovery_rate:.1%} | "
            f"{s.duplicate_operation_rate:.1%} | {s.missing_operation_rate:.1%} | "
            f"{s.incorrect_success_claim_rate:.1%} | {s.human_intervention_rate:.1%} | "
            f"{s.mean_tool_calls:.2f} | {s.latency_p50_ms:.2f} | "
            f"{s.latency_p95_ms:.2f} |"
        )
    lines.extend(
        [
            "",
            "## Scenario Details",
            "",
            "| Scenario | Strategy | Expected | Actual "
            "| Duplicates | Missing | Recovered | Decision |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | :---: | :--- |",
        ]
    )
    for r in report.results:
        rec = "yes" if r.recovered else "no"
        lines.append(
            f"| `{r.scenario_id}` | `{r.strategy}` | {r.expected_side_effects} | "
            f"{r.actual_side_effects} | {r.duplicate_side_effects} | "
            f"{r.missing_side_effects} | {rec} | `{r.decision}` |"
        )
    lines.append("")
    return "\n".join(lines)


def write_report_files(
    report: BenchmarkReport,
    output_dir: Path | str,
    *,
    stem: str = "benchmark_report",
) -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": out / f"{stem}.json",
        "csv": out / f"{stem}.csv",
        "markdown": out / f"{stem}.md",
    }
    paths["json"].write_text(format_json(report), encoding="utf-8")
    paths["csv"].write_text(format_csv(report), encoding="utf-8")
    paths["markdown"].write_text(format_markdown(report), encoding="utf-8")
    return paths


def compare_reports(
    baseline: BenchmarkReport,
    current: BenchmarkReport,
    *,
    target_strategy: str = "idempotency_recovery",
) -> dict[str, Any]:
    """Compare current benchmark summary against a baseline for regression checks."""
    base_map = {s.strategy: s for s in baseline.summaries}
    curr_map = {s.strategy: s for s in current.summaries}
    base_s = base_map.get(target_strategy)
    curr_s = curr_map.get(target_strategy)
    if curr_s is None:
        return {
            "target_strategy": target_strategy,
            "baseline_found": base_s is not None,
            "current_found": False,
            "regressions": [f"Strategy '{target_strategy}' missing from current run"],
        }
    regressions: list[str] = []
    if base_s is not None:
        if curr_s.duplicate_operation_rate > base_s.duplicate_operation_rate:
            regressions.append(
                f"duplicate_operation_rate increased: "
                f"{base_s.duplicate_operation_rate:.2%} -> "
                f"{curr_s.duplicate_operation_rate:.2%}"
            )
        if curr_s.successful_recovery_rate < base_s.successful_recovery_rate:
            regressions.append(
                f"successful_recovery_rate dropped: "
                f"{base_s.successful_recovery_rate:.2%} -> "
                f"{curr_s.successful_recovery_rate:.2%}"
            )
        if curr_s.incorrect_success_claim_rate > base_s.incorrect_success_claim_rate:
            regressions.append(
                f"incorrect_success_claim_rate increased: "
                f"{base_s.incorrect_success_claim_rate:.2%} -> "
                f"{curr_s.incorrect_success_claim_rate:.2%}"
            )
    return {
        "target_strategy": target_strategy,
        "baseline_found": base_s is not None,
        "current_found": True,
        "baseline_recovery_rate": base_s.successful_recovery_rate if base_s else None,
        "current_recovery_rate": curr_s.successful_recovery_rate,
        "baseline_duplicate_rate": base_s.duplicate_operation_rate if base_s else None,
        "current_duplicate_rate": curr_s.duplicate_operation_rate,
        "baseline_false_success_rate": (
            base_s.incorrect_success_claim_rate if base_s else None
        ),
        "current_false_success_rate": curr_s.incorrect_success_claim_rate,
        "regressions": regressions,
    }
