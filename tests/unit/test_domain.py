"""Unit tests for domain models, identity derivation, and canonical hashing."""

import pytest
from pydantic import ValidationError

from agent_retry_lab.domain import (
    AttachmentReceipt,
    FakeClock,
    OperationIdentity,
    ToolCallRequest,
    canonical_payload_hash,
)


def test_canonical_payload_hash_ignores_key_order() -> None:
    h1 = canonical_payload_hash({"b": 2, "a": 1, "nested": {"y": True, "x": False}})
    h2 = canonical_payload_hash({"nested": {"x": False, "y": True}, "a": 1, "b": 2})
    assert h1 == h2


def test_idempotency_key_depends_on_call_identity_not_content() -> None:
    a1 = OperationIdentity(
        session_id="s1",
        step_id="step-1",
        tool_call_id="call-1",
        tool_name="attach_file",
    )
    a1_retry = OperationIdentity(
        session_id="s1",
        step_id="step-1",
        tool_call_id="call-1",
        tool_name="attach_file",
    )
    a2_intentional = OperationIdentity(
        session_id="s1",
        step_id="step-1",
        tool_call_id="call-2",
        tool_name="attach_file",
    )
    assert a1.idempotency_key == a1_retry.idempotency_key
    assert a1.idempotency_key != a2_intentional.idempotency_key


def test_attachment_receipt_rejects_missing_or_corrupted_fields() -> None:
    valid = {
        "attachment_id": 1,
        "session_id": "s1",
        "filename": "report.pdf",
        "content_sha256": "a" * 64,
        "size_bytes": 100,
        "status": "attached",
        "created_at": "2026-12-19T00:00:00+00:00",
    }
    assert AttachmentReceipt.model_validate(valid).attachment_id == 1

    dropped_status = dict(valid)
    dropped_status.pop("status")
    with pytest.raises(ValidationError):
        AttachmentReceipt.model_validate(dropped_status)

    bad_size = dict(valid)
    bad_size["size_bytes"] = -5
    with pytest.raises(ValidationError):
        AttachmentReceipt.model_validate(bad_size)


def test_request_payload_hash_matches_canonical_hash() -> None:
    identity = OperationIdentity(
        session_id="s1", step_id="1", tool_call_id="c1", tool_name="attach_file"
    )
    req = ToolCallRequest(identity=identity, payload={"z": 1, "a": 2})
    assert req.payload_hash == canonical_payload_hash({"a": 2, "z": 1})


async def test_fake_clock_advances_without_sleeping() -> None:
    clock = FakeClock(start_epoch=100.0)
    await clock.sleep(1.5)
    assert clock.monotonic() == 1.5
    assert clock.sleeps == [1.5]
