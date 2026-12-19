"""Unit tests for redaction and bounded agent permissions."""

import json
from pathlib import Path

import pytest

from agent_retry_lab.agents import (
    OllamaPlanner,
    PermissionPolicy,
)
from agent_retry_lab.domain import OllamaUnavailableError, PermissionDeniedError
from agent_retry_lab.storage import SqlExecutionLedger
from agent_retry_lab.tracking import (
    REDACTED_VALUE,
    StructuredAuditLogger,
    redact_mapping,
)


def test_redact_mapping_strips_secrets_and_private_reasoning() -> None:
    raw = {
        "tool": "attach_file",
        "api_key": "sk-secret",
        "nested": {
            "Authorization": "Bearer abc",
            "reasoning": "private chain of thought",
            "safe": "visible",
        },
        "items": [{"token": "xyz", "ok": 1}],
    }
    redacted = redact_mapping(raw)
    assert redacted["tool"] == "attach_file"
    assert redacted["api_key"] == REDACTED_VALUE
    assert redacted["nested"]["Authorization"] == REDACTED_VALUE
    assert redacted["nested"]["reasoning"] == REDACTED_VALUE
    assert redacted["nested"]["safe"] == "visible"
    assert redacted["items"][0]["token"] == REDACTED_VALUE
    assert redacted["items"][0]["ok"] == 1


def test_structured_audit_logger_persists_redacted_jsonl_and_db(tmp_path: Path) -> None:
    ledger = SqlExecutionLedger("sqlite:///:memory:")
    log_file = tmp_path / "audit.jsonl"
    logger = StructuredAuditLogger(ledger, jsonl_path=log_file)
    logger.log(
        session_id="s1",
        event_type="tool_call",
        tool_name="attach_file",
        payload={"api_secret": "should-not-appear", "filename": "a.txt"},
    )
    events = ledger.list_audit_events(session_id="s1")
    assert len(events) == 1
    assert events[0]["payload"]["api_secret"] == REDACTED_VALUE
    assert events[0]["payload"]["filename"] == "a.txt"

    line = json.loads(log_file.read_text(encoding="utf-8").strip())
    assert line["payload"]["api_secret"] == REDACTED_VALUE
    ledger.dispose()


def test_permission_policy_blocks_disallowed_revoked_and_over_limit() -> None:
    policy = PermissionPolicy(
        allowed_tools=frozenset({"attach_file"}),
        max_operations_per_session=2,
        revoked_sessions=frozenset({"revoked-1"}),
    )
    policy.check_allowed(session_id="s1", tool_name="attach_file", operations_so_far=1)

    with pytest.raises(PermissionDeniedError):
        policy.check_allowed(
            session_id="s1", tool_name="delete_prod", operations_so_far=0
        )

    with pytest.raises(PermissionDeniedError):
        policy.check_allowed(
            session_id="revoked-1", tool_name="attach_file", operations_so_far=0
        )

    with pytest.raises(PermissionDeniedError):
        policy.check_allowed(
            session_id="s1", tool_name="attach_file", operations_so_far=2
        )


async def test_ollama_planner_uses_mocked_http_and_degrades_cleanly() -> None:
    class FakeResp:
        def __init__(self, status_code: int, body: dict[str, object]) -> None:
            self.status_code = status_code
            self._body = body

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError("http error")

        def json(self) -> dict[str, object]:
            return self._body

    class FakeClient:
        def __init__(self, resp: FakeResp) -> None:
            self._resp = resp

        async def get(self, _url: str) -> FakeResp:
            return self._resp

        async def post(self, _url: str, json: dict[str, object]) -> FakeResp:
            _ = json
            return self._resp

        async def aclose(self) -> None:
            return None

    good_resp = FakeResp(
        200,
        {
            "response": json.dumps(
                {
                    "action": "call_tool",
                    "tool_name": "attach_file",
                    "summary": "Attach requested file safely.",
                }
            )
        },
    )
    planner = OllamaPlanner(http_client=FakeClient(good_resp))
    assert await planner.is_available() is True
    action = await planner.plan(
        task_description="Attach report",
        available_tools=["attach_file"],
        evidence={},
    )
    assert action.action == "call_tool"
    assert action.tool_name == "attach_file"

    bad_resp = FakeResp(200, {"response": "not-json"})
    bad_planner = OllamaPlanner(http_client=FakeClient(bad_resp))
    with pytest.raises(OllamaUnavailableError):
        await bad_planner.plan(
            task_description="Attach report",
            available_tools=["attach_file"],
            evidence={},
        )
