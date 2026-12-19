"""Built-in reproducible failure scenarios inspired by real agent incidents."""

from dataclasses import dataclass

from agent_retry_lab.domain.enums import FaultPhase, FaultType
from agent_retry_lab.domain.models import AttachmentPayload, FaultSpec
from agent_retry_lab.simulation.faults import FaultSchedule
from agent_retry_lab.simulation.oracle import sha256_bytes


@dataclass(frozen=True, slots=True)
class ScenarioDefinition:
    """Self-contained synthetic experiment definition."""

    scenario_id: str
    title: str
    description: str
    hypothesis: str
    schedule: FaultSchedule
    supports_server_idempotency: bool = False
    supports_status_lookup: bool = True
    logical_calls: int = 1
    identical_content_distinct_calls: bool = False
    concurrent_duplicates: int = 0
    restart_after_first_attempt: bool = False
    reference: str | None = None


def default_attachment_payload(
    *,
    filename: str = "report.pdf",
    content: bytes = b"synthetic-agent-retry-lab-report",
    mime_type: str = "application/pdf",
) -> dict[str, object]:
    return AttachmentPayload(
        filename=filename,
        content_sha256=sha256_bytes(content),
        size_bytes=len(content),
        mime_type=mime_type,
    ).model_dump()


def build_scenarios(*, seed: int = 42) -> list[ScenarioDefinition]:
    """Return the canonical deterministic scenario suite."""
    return [
        ScenarioDefinition(
            scenario_id="attach_file_lost_response",
            title="Lost response after attachment commit",
            description=(
                "Attempt 1 commits the attachment to SQLite, then drops the "
                "response before the caller receives confirmation."
            ),
            hypothesis=(
                "Naive retries create 2 attachments while claiming 1 success. "
                "Idempotent or status-reconciling recovery yields exactly 1."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.LOST_RESPONSE,
                        phase=FaultPhase.POST_COMMIT,
                        message="Connection reset after server commit",
                    )
                },
                seed=seed,
            ),
            supports_server_idempotency=False,
            supports_status_lookup=True,
            reference="https://github.com/coder/coder/issues/27646",
        ),
        ScenarioDefinition(
            scenario_id="attach_file_pre_timeout",
            title="Pre-execution timeout before commit",
            description=(
                "Attempts 1 and 2 time out before reaching the target tool. "
                "Attempt 3 succeeds cleanly."
            ),
            hypothesis=(
                "Safe pre-execution retries recover with 1 attachment and no "
                "duplicates. A zero-retry or too-low retry policy misses the write."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.TIMEOUT,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="Upstream gateway timeout before execution",
                        delay_seconds=0.05,
                    ),
                    2: FaultSpec(
                        fault_type=FaultType.SERVICE_UNAVAILABLE,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="HTTP 503 service unavailable",
                        delay_seconds=0.1,
                    ),
                },
                seed=seed,
            ),
        ),
        ScenarioDefinition(
            scenario_id="attach_file_worker_crash",
            title="Worker crash after commit and process restart",
            description=(
                "The target commits the attachment, then the worker crashes "
                "before saving the tool result. A restarted runner resumes."
            ),
            hypothesis=(
                "Blind replay after restart duplicates the attachment; persistent "
                "ledger state plus reconciliation prevents duplicate writes."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.WORKER_CRASH,
                        phase=FaultPhase.POST_COMMIT,
                        message="Worker terminated before persisting receipt",
                    )
                },
                seed=seed,
            ),
            restart_after_first_attempt=True,
            reference="https://github.com/langchain-ai/langgraph/issues/9106",
        ),
        ScenarioDefinition(
            scenario_id="attach_file_corrupted_payload",
            title="Post-execution corrupted tool response",
            description=(
                "Target executes successfully, then the proxy strips a required "
                "field from the response payload."
            ),
            hypothesis=(
                "Schema validation detects the degraded payload instead of "
                "returning an unverified success claim, without duplicating writes."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.CORRUPTED_PAYLOAD,
                        phase=FaultPhase.POST_CORRUPTION,
                        message="Response payload missing required fields",
                        corruption_mode="drop_status",
                    )
                },
                seed=seed,
                allow_corruption_passthrough=True,
            ),
            reference="https://aws.amazon.com/blogs/architecture/resilience-testing-your-agents-on-amazon-bedrock-agentcore/",
        ),
        ScenarioDefinition(
            scenario_id="attach_file_no_lookup_api",
            title="Lost response on non-idempotent API without status lookup",
            description=(
                "External API lacks both server idempotency keys and read-only "
                "status lookup. Attempt 1 commits and loses the response."
            ),
            hypothesis=(
                "Without idempotency or lookup, automatic retry is unsafe; safe "
                "recovery escalates to human review with 1 committed attachment."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.LOST_RESPONSE,
                        phase=FaultPhase.POST_COMMIT,
                        message="Timeout after commit on non-idempotent endpoint",
                    )
                },
                seed=seed,
            ),
            supports_server_idempotency=False,
            supports_status_lookup=False,
        ),
        ScenarioDefinition(
            scenario_id="attach_file_delayed_success",
            title="Delayed response without error",
            description=(
                "Tool commits cleanly after a synthetic delay without failing."
            ),
            hypothesis=(
                "All strategies produce exactly 1 attachment with zero duplicates."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.DELAYED_RESPONSE,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="Simulated network jitter delay",
                        delay_seconds=0.05,
                    )
                },
                seed=seed,
            ),
        ),
        ScenarioDefinition(
            scenario_id="attach_file_intentional_duplicate",
            title="Two intentional identical attachments",
            description=(
                "Caller intentionally submits two separate tool calls with "
                "identical file bytes and filenames."
            ),
            hypothesis=(
                "Call-identity keys allow both distinct calls to commit "
                "(2 attachments), avoiding over-deduplication by content hash."
            ),
            schedule=FaultSchedule(seed=seed),
            logical_calls=2,
            identical_content_distinct_calls=True,
        ),
        ScenarioDefinition(
            scenario_id="attach_file_concurrent_burst",
            title="Concurrent duplicate delivery race",
            description=(
                "Three concurrent workers submit the exact same logical tool "
                "call simultaneously."
            ),
            hypothesis=(
                "Idempotency guard allows exactly 1 target write and replays "
                "the stored receipt or reconciles for the other callers."
            ),
            schedule=FaultSchedule(seed=seed),
            concurrent_duplicates=3,
        ),
        ScenarioDefinition(
            scenario_id="attach_file_partial_then_lost",
            title="Pre-execution partial failure followed by lost response",
            description=(
                "Attempt 1 fails pre-execution (retryable). Attempt 2 commits "
                "and loses its response."
            ),
            hypothesis=(
                "Safe engine retries attempt 1, then stops blind retries after "
                "attempt 2's ambiguous outcome and reconciles via lookup."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.PARTIAL_FAILURE,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="Transient partial failure before write",
                    ),
                    2: FaultSpec(
                        fault_type=FaultType.LOST_RESPONSE,
                        phase=FaultPhase.POST_COMMIT,
                        message="Response lost after commit on retry",
                    ),
                },
                seed=seed,
            ),
        ),
        ScenarioDefinition(
            scenario_id="attach_file_validation_error",
            title="Permanent validation error",
            description=(
                "Target rejects the payload before execution due to a permanent "
                "validation error."
            ),
            hypothesis=(
                "Safe classifier stops immediately without wasting retries; "
                "target oracle remains empty (0 writes)."
            ),
            schedule=FaultSchedule(
                attempt_faults={
                    1: FaultSpec(
                        fault_type=FaultType.VALIDATION_ERROR,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="Invalid attachment metadata",
                    ),
                    2: FaultSpec(
                        fault_type=FaultType.VALIDATION_ERROR,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="Invalid attachment metadata",
                    ),
                    3: FaultSpec(
                        fault_type=FaultType.VALIDATION_ERROR,
                        phase=FaultPhase.PRE_EXECUTION,
                        message="Invalid attachment metadata",
                    ),
                },
                seed=seed,
            ),
            logical_calls=0,
        ),
    ]


def get_scenario(scenario_id: str, *, seed: int = 42) -> ScenarioDefinition:
    for scenario in build_scenarios(seed=seed):
        if scenario.scenario_id == scenario_id:
            return scenario
    raise KeyError(f"Unknown scenario_id: {scenario_id}")
