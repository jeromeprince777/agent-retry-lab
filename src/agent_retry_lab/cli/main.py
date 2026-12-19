"""Developer-friendly Typer + Rich CLI for Agent Retry Lab."""

import asyncio
import json
import os
import platform
import sqlite3
import tempfile
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from agent_retry_lab import __version__
from agent_retry_lab.agents.ollama import OllamaPlanner
from agent_retry_lab.benchmarks.metrics import BenchmarkReport
from agent_retry_lab.benchmarks.reporters import (
    format_csv,
    format_json,
    format_markdown,
    write_report_files,
)
from agent_retry_lab.benchmarks.runner import run_benchmark, run_single_scenario
from agent_retry_lab.ci.gate import GateThresholds, run_ci_gate
from agent_retry_lab.domain.enums import StrategyName
from agent_retry_lab.simulation.scenarios import build_scenarios, get_scenario
from agent_retry_lab.storage.ledger import SqlExecutionLedger

app = typer.Typer(
    name="agent-retry-lab",
    help="Simulate AI agent tool failures, detect duplicates, and evaluate recovery.",
    no_args_is_help=True,
)
console = Console()


def _default_db_url() -> str:
    return os.getenv("AGENT_RETRY_LAB_DB_URL", "sqlite:///agent_retry_lab.db")


@app.command()
def init(
    db_url: Annotated[
        str | None,
        typer.Option("--db-url", help="SQLAlchemy ledger database URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """Initialize the local execution ledger database."""
    url = db_url or _default_db_url()
    ledger = SqlExecutionLedger(url)
    ledger.dispose()
    payload = {"status": "initialized", "db_url": url, "version": __version__}
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return
    console.print(f"[green]Initialized Agent Retry Lab ledger:[/green] {url}")


@app.command()
def simulate(
    scenario: Annotated[
        str,
        typer.Option("--scenario", "-s", help="Scenario ID to run."),
    ] = "attach_file_lost_response",
    strategy: Annotated[
        StrategyName,
        typer.Option("--strategy", help="Recovery strategy to evaluate."),
    ] = StrategyName.NAIVE_RETRY,
    seed: Annotated[int, typer.Option("--seed", help="Deterministic seed.")] = 42,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """Run one controlled failure simulation scenario."""
    try:
        definition = get_scenario(scenario, seed=seed)
    except KeyError as exc:
        available = ", ".join(s.scenario_id for s in build_scenarios(seed=seed))
        console.print(f"[red]{exc}[/red]\nAvailable scenarios: {available}")
        raise typer.Exit(code=2) from exc

    with tempfile.TemporaryDirectory(prefix="arl_sim_") as tmp:
        result = asyncio.run(
            run_single_scenario(
                scenario=definition,
                strategy=strategy,
                work_dir=Path(tmp),
            )
        )

    if json_output:
        typer.echo(result.model_dump_json(indent=2))
        return

    table = Table(title=f"Simulation: {definition.title}")
    table.add_column("Metric", style="bold")
    table.add_column("Value")
    table.add_row("Scenario", result.scenario_id)
    table.add_row("Strategy", result.strategy)
    table.add_row("Expected side effects", str(result.expected_side_effects))
    table.add_row("Actual side effects (oracle)", str(result.actual_side_effects))
    table.add_row("Duplicates", str(result.duplicate_side_effects))
    table.add_row("Missing", str(result.missing_side_effects))
    table.add_row("False success claim", str(result.incorrect_success_claim))
    table.add_row("Recovered safely", str(result.recovered))
    table.add_row("Final status", result.final_status)
    table.add_row("Decision", result.decision)
    table.add_row("Tool calls sent", str(result.tool_calls_sent))
    console.print(table)


@app.command()
def run(
    strategy: Annotated[
        StrategyName,
        typer.Option("--strategy", help="Strategy to run across all scenarios."),
    ] = StrategyName.IDEMPOTENCY_RECOVERY,
    seed: Annotated[int, typer.Option("--seed", help="Deterministic seed.")] = 42,
    db_url: Annotated[
        str | None,
        typer.Option("--db-url", help="Store experiment results in this ledger URL."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """Run all built-in scenarios with a single strategy and persist the run."""
    report = asyncio.run(run_benchmark(strategies=[strategy], seed=seed))
    ledger = SqlExecutionLedger(db_url or _default_db_url())
    try:
        ledger.save_experiment(
            experiment_id=report.experiment_id,
            name=f"run-{strategy.value}",
            seed=seed,
            report=report.model_dump(),
            has_regressions=any(
                s.duplicate_operation_rate > 0 or s.missing_operation_rate > 0
                for s in report.summaries
            ),
        )
    finally:
        ledger.dispose()

    if json_output:
        typer.echo(format_json(report))
        return
    console.print(format_markdown(report))


@app.command()
def benchmark(
    seed: Annotated[int, typer.Option("--seed", help="Deterministic seed.")] = 42,
    output_dir: Annotated[
        Path,
        typer.Option("--output-dir", "-o", help="Directory for JSON/CSV/MD reports."),
    ] = Path("reports"),
    db_url: Annotated[
        str | None,
        typer.Option("--db-url", help="Persist experiment record to ledger DB."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print JSON summary to stdout."),
    ] = False,
) -> None:
    """Compare all built-in retry and recovery strategies across scenarios."""
    report = asyncio.run(run_benchmark(seed=seed))
    paths = write_report_files(report, output_dir)
    if db_url is not None:
        ledger = SqlExecutionLedger(db_url)
        try:
            ledger.save_experiment(
                experiment_id=report.experiment_id,
                name="full-benchmark",
                seed=seed,
                report=report.model_dump(),
            )
        finally:
            ledger.dispose()

    if json_output:
        typer.echo(format_json(report))
        return

    table = Table(title=f"Benchmark Summary (seed={seed}, id={report.experiment_id})")
    table.add_column("Strategy")
    table.add_column("Recovery", justify="right")
    table.add_column("Duplicates", justify="right")
    table.add_column("Missing", justify="right")
    table.add_column("False Success", justify="right")
    table.add_column("Human Review", justify="right")
    table.add_column("Avg Calls", justify="right")
    for s in report.summaries:
        table.add_row(
            s.strategy,
            f"{s.successful_recovery_rate:.1%}",
            f"{s.duplicate_operation_rate:.1%}",
            f"{s.missing_operation_rate:.1%}",
            f"{s.incorrect_success_claim_rate:.1%}",
            f"{s.human_intervention_rate:.1%}",
            f"{s.mean_tool_calls:.2f}",
        )
    console.print(table)
    console.print(
        f"Reports written: {paths['json']}, {paths['csv']}, {paths['markdown']}"
    )


@app.command()
def report(
    input_file: Annotated[
        Path,
        typer.Option("--input", "-i", help="Path to benchmark JSON report."),
    ],
    fmt: Annotated[
        str,
        typer.Option("--format", "-f", help="Output format: json, csv, or markdown."),
    ] = "markdown",
) -> None:
    """Render an existing benchmark JSON artifact as JSON, CSV, or Markdown."""
    if not input_file.exists():
        console.print(f"[red]Report file not found:[/red] {input_file}")
        raise typer.Exit(code=2)
    loaded = BenchmarkReport.model_validate_json(input_file.read_text(encoding="utf-8"))
    fmt_lower = fmt.lower()
    if fmt_lower == "json":
        typer.echo(format_json(loaded))
    elif fmt_lower == "csv":
        typer.echo(format_csv(loaded))
    elif fmt_lower in {"md", "markdown"}:
        typer.echo(format_markdown(loaded))
    else:
        console.print(f"[red]Unsupported format:[/red] {fmt} (use json, csv, markdown)")
        raise typer.Exit(code=2)


@app.command()
def inspect(
    db_url: Annotated[
        str | None,
        typer.Option("--db-url", help="SQLAlchemy ledger database URL."),
    ] = None,
    session_id: Annotated[
        str | None,
        typer.Option("--session-id", help="Optional session filter."),
    ] = None,
    limit: Annotated[int, typer.Option("--limit", help="Max records to display.")] = 50,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON output."),
    ] = False,
) -> None:
    """Inspect persisted execution attempts, audit events, and experiments."""
    ledger = SqlExecutionLedger(db_url or _default_db_url())
    try:
        attempts = ledger.list_attempts(session_id=session_id, limit=limit)
        experiments = ledger.list_experiments(limit=limit)
        audit_events = ledger.list_audit_events(session_id=session_id, limit=limit)
    finally:
        ledger.dispose()

    payload = {
        "experiments": experiments,
        "attempts": attempts,
        "audit_events": audit_events,
    }
    if json_output:
        typer.echo(json.dumps(payload, indent=2))
        return

    console.print(
        f"Experiments: {len(experiments)} | Attempts: {len(attempts)} | "
        f"Audit events: {len(audit_events)}"
    )
    for exp in experiments[:5]:
        console.print(f"- {exp['experiment_id']} ({exp['name']}, seed={exp['seed']})")


@app.command()
def doctor(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Print structured JSON diagnostics."),
    ] = False,
) -> None:
    """Check Python, SQLite, package version, and optional Ollama availability."""
    ollama = OllamaPlanner()
    ollama_ok = asyncio.run(ollama.is_available())
    checks = {
        "package_version": __version__,
        "python_version": platform.python_version(),
        "python_ok": tuple(int(p) for p in platform.python_version().split(".")[:2])
        >= (3, 12),
        "sqlite_version": sqlite3.sqlite_version,
        "default_db_url": _default_db_url(),
        "postgres_test_url_set": bool(os.getenv("TEST_DATABASE_URL")),
        "ollama_base_url": ollama.base_url,
        "ollama_available": ollama_ok,
    }
    if json_output:
        typer.echo(json.dumps(checks, indent=2))
        return

    table = Table(title="Agent Retry Lab Doctor")
    table.add_column("Check", style="bold")
    table.add_column("Status")
    table.add_row("Package version", __version__)
    py_status = "OK" if checks["python_ok"] else "NEED >=3.12"
    table.add_row("Python", f"{checks['python_version']} ({py_status})")
    table.add_row("SQLite", sqlite3.sqlite_version)
    table.add_row("Default DB URL", str(checks["default_db_url"]))
    table.add_row(
        "PostgreSQL test URL",
        "configured" if checks["postgres_test_url_set"] else "not set (optional)",
    )
    ollama_status = (
        f"reachable ({ollama.base_url})"
        if ollama_ok
        else "unreachable (offline mock active)"
    )
    table.add_row("Ollama (optional)", ollama_status)
    console.print(table)


@app.command()
def gate(
    seed: Annotated[int, typer.Option("--seed", help="Deterministic seed.")] = 42,
    baseline: Annotated[
        Path | None,
        typer.Option("--baseline", help="Optional baseline benchmark JSON file."),
    ] = None,
    summary_file: Annotated[
        Path | None,
        typer.Option(
            "--summary-file",
            help="Write Markdown summary (e.g. $GITHUB_STEP_SUMMARY).",
        ),
    ] = None,
    max_duplicate_rate: Annotated[float, typer.Option("--max-duplicate-rate")] = 0.0,
    min_recovery_rate: Annotated[float, typer.Option("--min-recovery-rate")] = 1.0,
    max_missing_rate: Annotated[float, typer.Option("--max-missing-rate")] = 0.0,
    max_false_success_rate: Annotated[
        float, typer.Option("--max-false-success-rate")
    ] = 0.0,
) -> None:
    """Run deterministic reliability regression gate suitable for CI."""
    thresholds = GateThresholds(
        max_duplicate_rate=max_duplicate_rate,
        min_recovery_rate=min_recovery_rate,
        max_missing_rate=max_missing_rate,
        max_incorrect_success_rate=max_false_success_rate,
    )
    outcome = asyncio.run(
        run_ci_gate(baseline_path=baseline, seed=seed, thresholds=thresholds)
    )
    if summary_file is not None:
        summary_file.parent.mkdir(parents=True, exist_ok=True)
        with summary_file.open("a", encoding="utf-8") as fh:
            fh.write(outcome.summary_markdown)
    console.print(outcome.summary_markdown)
    if not outcome.passed:
        raise typer.Exit(code=1)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
