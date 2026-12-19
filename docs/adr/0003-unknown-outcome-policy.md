# ADR 0003 — Never Blindly Retry Unknown Outcomes

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

When a tool call commits on the target server and the response is lost, times out, crashes the worker, or returns corrupted fields, the caller does not know whether the side effect succeeded. Blindly retrying risks duplicate charges, emails, or attachments.

## Decision

Split failures into `PRE_EXECUTION`, `POST_COMMIT`, and `POST_CORRUPTION` phases:

- Retry automatically only on classified transient `PRE_EXECUTION` errors within retry limits, budgets, and circuit breaker bounds.
- On `POST_COMMIT` or `POST_CORRUPTION` outcomes, perform a read-only status lookup when supported.
- When status lookup is unavailable, persist `HUMAN_REVIEW_REQUIRED` and escalate honestly instead of fabricating success or retrying blindly.

## Consequences

- Zero silent duplicates on non-idempotent APIs under lost-response faults.
- Lower automated completion on APIs lacking both idempotency and status lookups, accurately surfacing the need for human verification.
