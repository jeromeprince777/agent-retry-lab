# ADR 0001 — Separate Execution Ledger from Target Side-Effect Oracle

- **Status:** Accepted
- **Date:** 2026-12-19

## Context

In [langchain-ai/langgraph#9106](https://github.com/langchain-ai/langgraph/issues/9106), existing tests checked only the graph's final state and invocation count. Both looked correct even while a sibling node executed its side effect 2–4 times.

## Decision

Keep the harness execution ledger (`SqlExecutionLedger`) in a separate database from the synthetic target tool's append-only side-effect store (`SqliteTargetOracle`).

## Consequences

- Bugs in retry, checkpointing, or idempotency logic cannot hide duplicate or missing writes inside shared state.
- Benchmark metrics (`duplicate_operation_rate`, `missing_operation_rate`, `incorrect_success_claim_rate`) compare caller claims directly against oracle ground truth.
- Slightly more setup per scenario (two temp DB files), which runs in milliseconds on SQLite.
