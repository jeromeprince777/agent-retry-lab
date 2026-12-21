"""Documented FastAPI service exposing simulations, benchmarks, and audit trails."""

import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError

from agent_retry_lab import __version__
from agent_retry_lab.benchmarks.metrics import BenchmarkReport
from agent_retry_lab.benchmarks.reporters import (
    format_csv,
    format_json,
    format_markdown,
)
from agent_retry_lab.benchmarks.runner import (
    DEFAULT_STRATEGIES,
    run_benchmark,
    run_single_scenario,
)
from agent_retry_lab.domain.enums import StrategyName
from agent_retry_lab.simulation.scenarios import build_scenarios, get_scenario
from agent_retry_lab.storage.ledger import SqlExecutionLedger
from agent_retry_lab.tracking.audit import redact_mapping


class SimulationRequest(BaseModel):
    scenario_id: str = Field(default="attach_file_lost_response", min_length=1)
    strategy: StrategyName = StrategyName.NAIVE_RETRY
    seed: int = 42


class ExperimentCreateRequest(BaseModel):
    name: str = Field(default="experiment", min_length=1, max_length=120)
    seed: int = 42
    strategies: list[StrategyName] = Field(
        default_factory=lambda: list(DEFAULT_STRATEGIES)
    )
    scenario_ids: list[str] | None = None


def create_app(*, db_url: str | None = None) -> FastAPI:
    resolved_db_url = db_url or os.getenv(
        "AGENT_RETRY_LAB_DB_URL", "sqlite:///agent_retry_lab.db"
    )
    ledger_ref: dict[str, SqlExecutionLedger] = {}

    def _get_ledger() -> SqlExecutionLedger:
        instance = ledger_ref.get("instance")
        if instance is None:
            instance = SqlExecutionLedger(resolved_db_url)
            ledger_ref["instance"] = instance
            api.state.ledger = instance
        return instance

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # Allow app to start so /health reports liveness and /ready returns 503.
        with suppress(SQLAlchemyError, OSError):
            _get_ledger()
        try:
            yield
        finally:
            instance = ledger_ref.pop("instance", None)
            if instance is not None:
                instance.dispose()

    api = FastAPI(
        title="Agent Retry Lab API",
        description=(
            "Reliability testing API for simulating AI agent tool failures, "
            "detecting duplicate side effects, and comparing recovery strategies."
        ),
        version=__version__,
        lifespan=lifespan,
    )

    cors_origins = os.getenv(
        "AGENT_RETRY_LAB_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    api.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in cors_origins if o.strip()],
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    api.state.ledger = None

    @api.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @api.get("/ready", tags=["system"], response_model=None)
    async def ready() -> dict[str, Any] | JSONResponse:
        try:
            experiments = _get_ledger().list_experiments(limit=1)
        except (SQLAlchemyError, OSError) as exc:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "not_ready",
                    "database": "unavailable",
                    "detail": str(exc),
                },
            )
        return {
            "status": "ready",
            "database": "connected",
            "has_experiments": bool(experiments),
        }

    @api.get("/api/v1/scenarios", tags=["scenarios"])
    async def list_scenarios(seed: int = 42) -> list[dict[str, Any]]:
        return [
            {
                "scenario_id": s.scenario_id,
                "title": s.title,
                "description": s.description,
                "hypothesis": s.hypothesis,
                "supports_server_idempotency": s.supports_server_idempotency,
                "supports_status_lookup": s.supports_status_lookup,
                "logical_calls": s.logical_calls,
                "reference": s.reference,
            }
            for s in build_scenarios(seed=seed)
        ]

    @api.post("/api/v1/simulations", tags=["simulations"])
    async def simulate_one(body: SimulationRequest) -> dict[str, Any]:
        try:
            scenario = get_scenario(body.scenario_id, seed=body.seed)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        with tempfile.TemporaryDirectory(prefix="arl_api_sim_") as tmp:
            result = await run_single_scenario(
                scenario=scenario,
                strategy=body.strategy,
                work_dir=Path(tmp),
            )
        _get_ledger().append_audit_event(
            session_id=f"sim-{body.scenario_id}-{body.seed}",
            event_type="simulation_completed",
            tool_name="attach_file",
            attempt_number=result.attempts,
            decision=result.decision,
            outcome=result.final_status,
            duration_ms=result.latency_ms,
            payload_redacted=redact_mapping(
                {
                    "scenario_id": result.scenario_id,
                    "strategy": result.strategy,
                    "expected_side_effects": result.expected_side_effects,
                    "actual_side_effects": result.actual_side_effects,
                    "duplicate_side_effects": result.duplicate_side_effects,
                    "incorrect_success_claim": result.incorrect_success_claim,
                }
            ),
        )
        return result.model_dump()

    @api.post("/api/v1/experiments", tags=["experiments"], status_code=201)
    async def create_experiment(body: ExperimentCreateRequest) -> dict[str, Any]:
        try:
            report = await run_benchmark(
                strategies=body.strategies,
                scenario_ids=body.scenario_ids,
                seed=body.seed,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        has_issues = any(
            s.duplicate_operation_rate > 0
            or s.missing_operation_rate > 0
            or s.incorrect_success_claim_rate > 0
            for s in report.summaries
            if s.strategy == StrategyName.IDEMPOTENCY_RECOVERY.value
        )
        ledger = _get_ledger()
        ledger.save_experiment(
            experiment_id=report.experiment_id,
            name=body.name,
            seed=body.seed,
            report=report.model_dump(),
            has_regressions=has_issues,
        )
        ledger.append_audit_event(
            session_id=report.experiment_id,
            event_type="experiment_completed",
            outcome="regressed" if has_issues else "passed",
            payload_redacted=redact_mapping(
                {
                    "name": body.name,
                    "seed": body.seed,
                    "scenario_count": len(report.scenarios),
                    "strategies": [s.strategy for s in report.summaries],
                    "has_regressions": has_issues,
                }
            ),
        )
        saved = ledger.get_experiment(report.experiment_id)
        if saved is None:
            raise HTTPException(
                status_code=500, detail="Saved experiment could not be reloaded"
            )
        return saved

    @api.get("/api/v1/experiments", tags=["experiments"])
    async def list_experiments(
        limit: int = Query(default=50, ge=1, le=200),
    ) -> list[dict[str, Any]]:
        return _get_ledger().list_experiments(limit=limit)

    @api.get("/api/v1/experiments/{experiment_id}", tags=["experiments"])
    async def get_experiment(experiment_id: str) -> dict[str, Any]:
        exp = _get_ledger().get_experiment(experiment_id)
        if exp is None:
            raise HTTPException(
                status_code=404,
                detail=f"Experiment '{experiment_id}' not found",
            )
        return exp

    @api.post("/api/v1/benchmarks/compare", tags=["benchmarks"])
    async def compare_strategies(body: ExperimentCreateRequest) -> dict[str, Any]:
        try:
            report = await run_benchmark(
                strategies=body.strategies,
                scenario_ids=body.scenario_ids,
                seed=body.seed,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ledger = _get_ledger()
        ledger.save_experiment(
            experiment_id=report.experiment_id,
            name=body.name,
            seed=body.seed,
            report=report.model_dump(),
        )
        ledger.append_audit_event(
            session_id=report.experiment_id,
            event_type="benchmark_compared",
            outcome="completed",
            payload_redacted=redact_mapping(
                {
                    "name": body.name,
                    "seed": body.seed,
                    "scenario_count": len(report.scenarios),
                    "strategies": [s.strategy for s in report.summaries],
                }
            ),
        )
        return report.model_dump()

    @api.get("/api/v1/executions", tags=["executions"])
    async def list_executions(
        session_id: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        ledger = _get_ledger()
        return {
            "attempts": ledger.list_attempts(session_id=session_id, limit=limit),
            "audit_events": ledger.list_audit_events(
                session_id=session_id, limit=limit
            ),
        }

    @api.get("/api/v1/reports/{experiment_id}", tags=["reports"])
    async def get_report(
        experiment_id: str,
        fmt: str = Query(default="json", alias="format"),
    ) -> PlainTextResponse:
        exp = _get_ledger().get_experiment(experiment_id)
        if exp is None:
            raise HTTPException(
                status_code=404,
                detail=f"Experiment '{experiment_id}' not found",
            )
        report = BenchmarkReport.model_validate(exp["report"])
        lower = fmt.lower()
        if lower == "json":
            return PlainTextResponse(format_json(report), media_type="application/json")
        if lower == "csv":
            return PlainTextResponse(format_csv(report), media_type="text/csv")
        if lower in {"md", "markdown"}:
            return PlainTextResponse(
                format_markdown(report), media_type="text/markdown"
            )
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format '{fmt}'. Use json, csv, or markdown.",
        )

    return api


app = create_app()
