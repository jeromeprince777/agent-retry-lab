"""Bounded agent runtime with deterministic safety checks and approval pauses."""

from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from agent_retry_lab.agents.permissions import PermissionPolicy
from agent_retry_lab.domain.clock import Clock, SystemClock
from agent_retry_lab.domain.enums import (
    OutcomeStatus,
    RecoveryDecision,
    StrategyName,
)
from agent_retry_lab.domain.errors import PermissionDeniedError
from agent_retry_lab.domain.models import (
    OperationIdentity,
    ToolCallRequest,
    ToolCallResult,
)
from agent_retry_lab.retry.policy import CircuitBreaker, RetryBudget, RetryPolicy
from agent_retry_lab.retry.strategies import execute_with_strategy
from agent_retry_lab.simulation.oracle import TargetTool
from agent_retry_lab.storage.ledger import SqlExecutionLedger
from agent_retry_lab.tracking.audit import StructuredAuditLogger


class AgentPlannedAction(BaseModel):
    """Structured tool decision emitted by a mock or Ollama model planner."""

    model_config = ConfigDict(frozen=True)

    action: Literal["call_tool", "request_human_review", "finish"]
    tool_name: str = "attach_file"
    summary: str = Field(min_length=1)


class AgentPlanner(Protocol):
    """Model boundary returning structured plans — never direct side effects."""

    async def plan(
        self,
        *,
        task_description: str,
        available_tools: list[str],
        evidence: dict[str, Any],
    ) -> AgentPlannedAction: ...


class DeterministicMockPlanner:
    """Offline deterministic planner used in automated tests and CI."""

    def __init__(self, *, preferred_tool: str = "attach_file") -> None:
        self._preferred_tool = preferred_tool

    async def plan(
        self,
        *,
        task_description: str,
        available_tools: list[str],
        evidence: dict[str, Any],
    ) -> AgentPlannedAction:
        if evidence.get("last_outcome") == OutcomeStatus.HUMAN_REVIEW_REQUIRED.value:
            return AgentPlannedAction(
                action="request_human_review",
                tool_name=self._preferred_tool,
                summary="Ambiguous side effect requires human verification.",
            )
        if evidence.get("completed_calls", 0) >= evidence.get("requested_calls", 1):
            return AgentPlannedAction(
                action="finish",
                tool_name=self._preferred_tool,
                summary=f"Completed task: {task_description}",
            )
        tool = (
            self._preferred_tool
            if self._preferred_tool in available_tools
            else (available_tools[0] if available_tools else self._preferred_tool)
        )
        return AgentPlannedAction(
            action="call_tool",
            tool_name=tool,
            summary=f"Select {tool} for task: {task_description}",
        )


class AgentTask(BaseModel):
    """Bounded workflow input for one agent execution session."""

    model_config = ConfigDict(frozen=True)

    session_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    requests: list[ToolCallRequest] = Field(min_length=1)
    approved_call_ids: frozenset[str] = Field(default_factory=frozenset)


class AgentRunReport(BaseModel):
    """Structured final report produced by ``BoundedAgent``."""

    model_config = ConfigDict(frozen=True)

    session_id: str
    status: Literal["completed", "awaiting_approval", "human_review_required", "denied"]
    evidence: dict[str, Any]
    results: list[ToolCallResult]
    pending_approvals: list[str]
    summary: str


class BoundedAgent:
    """Executes tasks through deterministic permissions, idempotency, and tracking."""

    def __init__(
        self,
        *,
        planner: AgentPlanner,
        target: TargetTool,
        ledger: SqlExecutionLedger,
        permissions: PermissionPolicy | None = None,
        policy: RetryPolicy | None = None,
        budget: RetryBudget | None = None,
        clock: Clock | None = None,
        audit_logger: StructuredAuditLogger | None = None,
    ) -> None:
        self._planner = planner
        self._target = target
        self._ledger = ledger
        self._permissions = permissions or PermissionPolicy()
        self._policy = policy or RetryPolicy()
        self._budget = budget or RetryBudget()
        self._clock: Clock = clock or SystemClock()
        self._audit = audit_logger or StructuredAuditLogger(ledger)

    async def run(self, task: AgentTask) -> AgentRunReport:
        self._ledger.ensure_session(
            task.session_id,
            strategy=StrategyName.AGENT_ASSISTED_RECOVERY.value,
        )
        breaker = CircuitBreaker(clock=self._clock)
        evidence: dict[str, Any] = {
            "requested_calls": len(task.requests),
            "completed_calls": 0,
            "supports_status_lookup": self._target.supports_status_lookup,
            "supports_server_idempotency": self._target.supports_server_idempotency,
        }
        results: list[ToolCallResult] = []
        pending_approvals: list[str] = []

        self._audit.log(
            session_id=task.session_id,
            event_type="task_started",
            payload={"description": task.description, "count": len(task.requests)},
        )

        ops_executed = 0
        for req in task.requests:
            plan = await self._planner.plan(
                task_description=task.description,
                available_tools=sorted(self._permissions.allowed_tools),
                evidence=evidence,
            )
            if plan.action == "request_human_review":
                return AgentRunReport(
                    session_id=task.session_id,
                    status="human_review_required",
                    evidence=evidence,
                    results=results,
                    pending_approvals=pending_approvals,
                    summary=plan.summary,
                )

            try:
                self._permissions.check_allowed(
                    session_id=task.session_id,
                    tool_name=req.identity.tool_name,
                    operations_so_far=ops_executed,
                )
            except PermissionDeniedError as exc:
                self._audit.log(
                    session_id=task.session_id,
                    operation_id=req.identity.operation_id,
                    event_type="permission_denied",
                    tool_name=req.identity.tool_name,
                    decision=RecoveryDecision.DENY_PERMISSION.value,
                    outcome=OutcomeStatus.DENIED.value,
                    payload={"reason": str(exc)},
                )
                results.append(
                    ToolCallResult(
                        operation_id=req.identity.operation_id,
                        idempotency_key=req.identity.idempotency_key,
                        status=OutcomeStatus.DENIED,
                        attempts=0,
                        tool_calls_sent=0,
                        decision=RecoveryDecision.DENY_PERMISSION,
                        error_type=type(exc).__name__,
                        error_message=str(exc),
                        claimed_success=False,
                    )
                )
                return AgentRunReport(
                    session_id=task.session_id,
                    status="denied",
                    evidence=evidence,
                    results=results,
                    pending_approvals=pending_approvals,
                    summary=str(exc),
                )

            if (
                self._permissions.requires_approval(req.identity.tool_name)
                and req.identity.tool_call_id not in task.approved_call_ids
            ):
                pending_approvals.append(req.identity.tool_call_id)
                self._audit.log(
                    session_id=task.session_id,
                    operation_id=req.identity.operation_id,
                    event_type="approval_requested",
                    tool_name=req.identity.tool_name,
                    decision=RecoveryDecision.ESCALATE_HUMAN_REVIEW.value,
                    outcome=OutcomeStatus.HUMAN_REVIEW_REQUIRED.value,
                )
                continue

            ops_executed += 1
            result = await execute_with_strategy(
                strategy=StrategyName.AGENT_ASSISTED_RECOVERY,
                request=req,
                target=self._target,
                ledger=self._ledger,
                clock=self._clock,
                policy=self._policy,
                budget=self._budget,
                breaker=breaker,
            )
            results.append(result)
            evidence["last_outcome"] = result.status.value
            evidence["last_decision"] = result.decision.value
            self._audit.log(
                session_id=task.session_id,
                operation_id=result.operation_id,
                event_type="tool_result_observed",
                tool_name=req.identity.tool_name,
                attempt_number=max(1, result.attempts),
                decision=result.decision.value,
                outcome=result.status.value,
                duration_ms=result.latency_ms,
                payload={
                    "replayed_from_cache": result.replayed_from_cache,
                    "tool_calls_sent": result.tool_calls_sent,
                },
            )
            if result.status == OutcomeStatus.SUCCEEDED:
                evidence["completed_calls"] += 1
            elif result.status == OutcomeStatus.HUMAN_REVIEW_REQUIRED:
                return AgentRunReport(
                    session_id=task.session_id,
                    status="human_review_required",
                    evidence=evidence,
                    results=results,
                    pending_approvals=pending_approvals,
                    summary="Escalated ambiguous tool outcome for human review.",
                )

        if pending_approvals:
            return AgentRunReport(
                session_id=task.session_id,
                status="awaiting_approval",
                evidence=evidence,
                results=results,
                pending_approvals=pending_approvals,
                summary=(
                    f"Waiting for approval on tool call(s): "
                    f"{', '.join(pending_approvals)}"
                ),
            )

        return AgentRunReport(
            session_id=task.session_id,
            status="completed",
            evidence=evidence,
            results=results,
            pending_approvals=[],
            summary=(
                f"Executed {evidence['completed_calls']}/{len(task.requests)} "
                "tool call(s) safely."
            ),
        )


def build_parallel_interrupt_task(
    *,
    session_id: str,
    payload_a: dict[str, Any],
    payload_b: dict[str, Any],
    approved_call_ids: frozenset[str],
) -> AgentTask:
    """Construct a two-branch approval task mirroring langgraph#9106."""
    return AgentTask(
        session_id=session_id,
        description="Approve two parallel attachment operations",
        requests=[
            ToolCallRequest(
                identity=OperationIdentity(
                    session_id=session_id,
                    step_id="parallel-step-1",
                    tool_call_id="approve-a",
                    tool_name="attach_file",
                ),
                payload=payload_a,
            ),
            ToolCallRequest(
                identity=OperationIdentity(
                    session_id=session_id,
                    step_id="parallel-step-1",
                    tool_call_id="approve-b",
                    tool_name="attach_file",
                ),
                payload=payload_b,
            ),
        ],
        approved_call_ids=approved_call_ids,
    )
