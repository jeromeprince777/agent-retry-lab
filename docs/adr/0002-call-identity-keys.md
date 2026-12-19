# ADR 0002 — Derive Idempotency Keys from Call Identity

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

Content-hash deduplication prevents retries of identical calls, but it also wrongly blocks a user or agent from intentionally attaching the same file twice or sending two identical notifications.

## Decision

Derive each operation's `idempotency_key` from `(session_id, step_id, tool_name, tool_call_id)` and store the canonical JSON SHA-256 `payload_hash` separately to detect key reuse with mutated payloads (`PayloadConflictError`). This mirrors the identity approach discussed in [coder/coder#27646](https://github.com/coder/coder/issues/27646).

## Consequences

- Retries of the same logical tool call deduplicate cleanly and return the cached receipt.
- Intentional separate calls with identical bytes receive distinct `tool_call_id` values and both execute.
- Callers must supply stable `tool_call_id` values across retries and restarts.
