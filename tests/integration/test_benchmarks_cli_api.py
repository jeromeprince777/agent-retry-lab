"""Tests for benchmarks, reporters, CI reliability gate, CLI, and FastAPI."""

import json
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from agent_retry_lab.api import create_app
from agent_retry_lab.benchmarks import (
    BenchmarkReport,
    compare_reports,
    format_csv,
    format_json,
    format_markdown,
    run_benchmark,
    write_report_files,
)
from agent_retry_lab.ci import GateThresholds, evaluate_gate
from agent_retry_lab.cli import app as cli_app
from agent_retry_lab.domain import StrategyName


async def test_benchmark_reports_and_ci_gate(tmp_path: Path) -> None:
    report = await run_benchmark(
        strategies=[StrategyName.NAIVE_RETRY, StrategyName.IDEMPOTENCY_RECOVERY],
        seed=42,
    )
    by_strat = {s.strategy: s for s in report.summaries}
    assert by_strat["naive_retry"].total_duplicates > 0
    assert by_strat["naive_retry"].incorrect_success_claim_rate == 0.6
    assert by_strat["naive_retry"].successful_recovery_rate == 0.4
    assert by_strat["idempotency_recovery"].duplicate_operation_rate == 0.0
    assert by_strat["idempotency_recovery"].successful_recovery_rate == 1.0
    assert by_strat["idempotency_recovery"].incorrect_success_claim_rate == 0.0

    corrupt_rows = {
        r.strategy: r
        for r in report.results
        if r.scenario_id == "attach_file_corrupted_payload"
    }
    assert corrupt_rows["naive_retry"].incorrect_success_claim is True
    assert corrupt_rows["naive_retry"].recovered is False
    assert corrupt_rows["idempotency_recovery"].incorrect_success_claim is False
    assert corrupt_rows["idempotency_recovery"].recovered is True

    paths = write_report_files(report, tmp_path)
    assert paths["json"].exists()
    assert paths["csv"].exists()
    assert paths["markdown"].exists()

    parsed = BenchmarkReport.model_validate_json(format_json(report))
    assert parsed.experiment_id == report.experiment_id
    assert "scenario_id,strategy," in format_csv(report)
    assert "## Strategy Summary" in format_markdown(report)

    diff = compare_reports(report, report)
    assert diff["regressions"] == []

    passing = evaluate_gate(report, thresholds=GateThresholds())
    assert passing.passed is True
    assert "PASS" in passing.summary_markdown

    failing = evaluate_gate(
        report,
        thresholds=GateThresholds(
            target_strategy="naive_retry", max_duplicate_rate=0.0
        ),
    )
    assert failing.passed is False
    assert failing.violations


def test_cli_commands_work_end_to_end(tmp_path: Path) -> None:
    runner = CliRunner()
    db_url = f"sqlite:///{(tmp_path / 'cli.db').as_posix()}"

    r_init = runner.invoke(cli_app, ["init", "--db-url", db_url, "--json"])
    assert r_init.exit_code == 0, r_init.output
    assert json.loads(r_init.output)["status"] == "initialized"

    r_sim = runner.invoke(
        cli_app,
        [
            "simulate",
            "-s",
            "attach_file_lost_response",
            "--strategy",
            "naive_retry",
            "--json",
        ],
    )
    assert r_sim.exit_code == 0, r_sim.output
    sim_data = json.loads(r_sim.output)
    assert sim_data["duplicate_side_effects"] == 1

    r_bench = runner.invoke(
        cli_app,
        ["benchmark", "--output-dir", str(tmp_path / "rep"), "--db-url", db_url],
    )
    assert r_bench.exit_code == 0, r_bench.output
    rep_json = tmp_path / "rep" / "benchmark_report.json"
    assert rep_json.exists()

    r_rep = runner.invoke(
        cli_app, ["report", "--input", str(rep_json), "--format", "csv"]
    )
    assert r_rep.exit_code == 0
    assert "scenario_id,strategy" in r_rep.output

    r_ins = runner.invoke(cli_app, ["inspect", "--db-url", db_url, "--json"])
    assert r_ins.exit_code == 0
    assert len(json.loads(r_ins.output)["experiments"]) == 1

    r_doc = runner.invoke(cli_app, ["doctor", "--json"])
    assert r_doc.exit_code == 0
    assert json.loads(r_doc.output)["python_ok"] is True

    r_gate = runner.invoke(cli_app, ["gate", "--seed", "42"])
    assert r_gate.exit_code == 0, r_gate.output

    # Exercise Rich text output paths, run, report formats/errors, and failing gate.
    assert runner.invoke(cli_app, ["init", "--db-url", db_url]).exit_code == 0
    assert (
        runner.invoke(
            cli_app,
            [
                "simulate",
                "-s",
                "attach_file_lost_response",
                "--strategy",
                "naive_retry",
            ],
        ).exit_code
        == 0
    )
    assert runner.invoke(cli_app, ["simulate", "-s", "unknown_scenario"]).exit_code == 2
    assert (
        runner.invoke(
            cli_app,
            ["run", "--strategy", "idempotency_recovery", "--db-url", db_url, "--json"],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli_app,
            ["run", "--strategy", "idempotency_recovery", "--db-url", db_url],
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli_app, ["report", "--input", str(rep_json), "--format", "json"]
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli_app, ["report", "--input", str(rep_json), "--format", "markdown"]
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            cli_app, ["report", "--input", str(rep_json), "--format", "xml"]
        ).exit_code
        == 2
    )
    assert (
        runner.invoke(
            cli_app, ["report", "--input", str(tmp_path / "missing.json")]
        ).exit_code
        == 2
    )
    assert runner.invoke(cli_app, ["inspect", "--db-url", db_url]).exit_code == 0
    assert runner.invoke(cli_app, ["doctor"]).exit_code == 0

    summary_file = tmp_path / "summary.md"
    r_gate_fail = runner.invoke(
        cli_app,
        [
            "gate",
            "--seed",
            "42",
            "--summary-file",
            str(summary_file),
            "--min-recovery-rate",
            "1.0",
            "--max-duplicate-rate",
            "-0.1",
        ],
    )
    assert r_gate_fail.exit_code == 1
    assert summary_file.exists()


def test_fastapi_endpoints_work_with_real_data(tmp_path: Path) -> None:
    app = create_app(db_url=f"sqlite:///{(tmp_path / 'api.db').as_posix()}")
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200

        scenarios = client.get("/api/v1/scenarios")
        assert scenarios.status_code == 200
        assert len(scenarios.json()) >= 8

        sim = client.post(
            "/api/v1/simulations",
            json={
                "scenario_id": "attach_file_lost_response",
                "strategy": "naive_retry",
                "seed": 42,
            },
        )
        assert sim.status_code == 200
        assert sim.json()["duplicate_side_effects"] == 1

        exp = client.post(
            "/api/v1/experiments",
            json={
                "name": "smoke-exp",
                "seed": 42,
                "strategies": ["naive_retry", "idempotency_recovery"],
            },
        )
        assert exp.status_code == 201
        exp_id = exp.json()["experiment_id"]

        listed = client.get("/api/v1/experiments")
        assert listed.status_code == 200
        assert any(row["experiment_id"] == exp_id for row in listed.json())

        assert client.get(f"/api/v1/experiments/{exp_id}").status_code == 200
        assert client.get("/api/v1/experiments/does-not-exist").status_code == 404
        assert (
            client.get(f"/api/v1/reports/{exp_id}?format=markdown").status_code == 200
        )
        assert client.get(f"/api/v1/reports/{exp_id}?format=csv").status_code == 200
        assert client.get(f"/api/v1/reports/{exp_id}?format=bad").status_code == 400
        executions = client.get("/api/v1/executions")
        assert executions.status_code == 200
        event_types = [ev["event_type"] for ev in executions.json()["audit_events"]]
        assert "simulation_completed" in event_types
        assert "experiment_completed" in event_types


def test_api_import_has_no_db_side_effect_and_ready_returns_503(
    tmp_path: Path,
) -> None:
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-c", "import agent_retry_lab.api; print('ok')"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
    )
    assert proc.stdout.strip() == "ok"
    assert not (tmp_path / "agent_retry_lab.db").exists()

    bad_app = create_app(db_url=f"sqlite:///{(tmp_path / 'bad').as_posix()}/missing.db")
    with TestClient(bad_app) as client:
        assert client.get("/health").status_code == 200
        resp = client.get("/ready")
        assert resp.status_code == 503
        assert resp.json()["status"] == "not_ready"
