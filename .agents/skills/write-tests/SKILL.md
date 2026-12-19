---
name: write-tests
description: Write deterministic unit, integration, restart, and concurrency tests for Agent Retry Lab.
---

# Write Tests

1. Use `FakeClock` and explicit seeds for deterministic, instant tests.
2. Separate tests into:
   - `tests/unit/` — pure logic, validation, hashing, classifier, redaction.
   - `tests/integration/` — SQLite/Postgres persistence, restarts (fresh connection or subprocess), CLI, FastAPI.
   - `tests/concurrency/` — `asyncio.gather` races across shared and competing guards.
3. Always verify side-effect counts directly from `SqliteTargetOracle` (never rely solely on caller return values).
4. Include negative cases: mutated-payload conflicts, non-idempotent APIs without status lookup, and intentional duplicate calls.
5. Run `uv run pytest --cov=agent_retry_lab --cov-report=term-missing`.
