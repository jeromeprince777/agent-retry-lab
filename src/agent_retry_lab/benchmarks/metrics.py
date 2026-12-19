"""Benchmark result models measuring real side-effect oracle outcomes."""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field


class ScenarioResult(BaseModel):
    """Measured outcome of running one strategy on one scenario."""

    model_config = ConfigDict(frozen=True)

    scenario_id: str
    strategy: str
    expected_side_effects: int = Field(ge=0)
    actual_side_effects: int = Field(ge=0)
    duplicate_side_effects: int = Field(ge=0)
    missing_side_effects: int = Field(ge=0)
    incorrect_success_claim: bool
    recovered: bool
    human_intervention: bool
    tool_calls_sent: int = Field(ge=0)
    attempts: int = Field(ge=0)
    final_status: str
    decision: str
    latency_ms: float = Field(ge=0.0)
    cpu_time_ms: float = Field(ge=0.0)
    peak_memory_kb: float = Field(ge=0.0)
    error_message: str | None = None


class StrategySummary(BaseModel):
    """Aggregated measured metrics for one strategy across all scenarios."""

    model_config = ConfigDict(frozen=True)

    strategy: str
    scenarios_run: int = Field(ge=0)
    duplicate_operation_rate: float = Field(ge=0.0, le=1.0)
    successful_recovery_rate: float = Field(ge=0.0, le=1.0)
    missing_operation_rate: float = Field(ge=0.0, le=1.0)
    incorrect_success_claim_rate: float = Field(ge=0.0, le=1.0)
    human_intervention_rate: float = Field(ge=0.0, le=1.0)
    mean_tool_calls: float = Field(ge=0.0)
    latency_p50_ms: float = Field(ge=0.0)
    latency_p95_ms: float = Field(ge=0.0)
    total_cpu_time_ms: float = Field(ge=0.0)
    max_peak_memory_kb: float = Field(ge=0.0)
    total_duplicates: int = Field(ge=0)
    total_missing: int = Field(ge=0)


class BenchmarkReport(BaseModel):
    """Complete deterministic benchmark run artifact."""

    model_config = ConfigDict(frozen=True)

    schema_version: str = "1.0"
    experiment_id: str
    package_version: str
    python_version: str
    seed: int
    generated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    scenarios: list[str]
    summaries: list[StrategySummary]
    results: list[ScenarioResult]
