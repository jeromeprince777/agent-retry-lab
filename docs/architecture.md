# Architecture

Agent Retry Lab uses thin, explicit boundaries separating planning, safety enforcement, persistence, and verification.

```mermaid
flowchart LR
    CLI["CLI (Typer/Rich)"] --> Runner["Experiment Runner"]
    API["REST API (FastAPI)"] --> Runner
    Gate["GitHub Action Gate"] --> Runner

    Runner --> Agent["BoundedAgent (Mock / Ollama)"]
    Agent --> Perms["PermissionPolicy"]
    Perms --> Retry["Retry & Classifier Engine"]
    Retry --> Guard["IdempotencyGuard"]
    Guard --> Proxy["SeededFaultProxy"]
    Proxy --> Oracle["SqliteTargetOracle"]

    Guard --> Ledger[("Execution Ledger (SQLite / Postgres)")]
    Oracle --> SideEffects[("Oracle Attachments Store")]
    Runner --> Eval["Metrics & Reporters"]
    Ledger --> Eval
    SideEffects --> Eval
```

## Module Layout

- `domain/` — enums, exceptions, injectable `Clock`, Pydantic models, canonical hashing, and call-identity key derivation.
- `simulation/` — isolated SQLite target oracle, `SeededFaultProxy`, and canonical scenario suite.
- `storage/` — SQLAlchemy 2.0 execution ledger supporting SQLite (WAL) and PostgreSQL (`TEST_DATABASE_URL`).
- `idempotency/` — atomic claim, payload-hash conflict rejection, cached receipt replay, status lookup reconciliation, and `IN_PROGRESS` protection.
- `retry/` — deterministic failure classifier, full-jitter exponential backoff, retry budget, circuit breaker, and strategy implementations.
- `tracking/` — redacted structured audit logging (DB + optional JSONL) stripping credentials and private reasoning fields.
- `agents/` — live execution-time permissions, `BoundedAgent`, `DeterministicMockPlanner`, and optional `OllamaPlanner`.
- `benchmarks/` — scenario runner measuring real oracle side effects, latency, CPU, and peak memory via `tracemalloc`, with JSON/CSV/Markdown reporters.
- `cli/` — Typer + Rich command suite (`init`, `simulate`, `run`, `benchmark`, `report`, `inspect`, `doctor`, `gate`).
- `api/` — documented FastAPI service powering the dashboard and automation clients.
- `ci/` — deterministic regression gate comparing against committed baselines.
