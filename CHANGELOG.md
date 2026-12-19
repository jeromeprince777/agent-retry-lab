# Changelog

All notable changes to Agent Retry Lab are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] — `0.1.0.dev0`

### Added
- **Domain models & fault taxonomy**: `FaultPhase`, `FaultType`, `OutcomeStatus`, `LedgerStatus`, `RecoveryDecision`, canonical SHA-256 payload hashing, call-identity idempotency key derivation, injectable `Clock` (`SystemClock` / `FakeClock`), and strict Pydantic receipt contracts (`AttachmentReceipt`).
- **Simulation engine**: isolated `SqliteTargetOracle` (separate from the execution ledger), `SeededFaultProxy` supporting pre-execution errors, post-commit lost responses, worker crashes, delayed responses, partial failures, validation errors, corrupted payloads, and 10 reproducible scenarios.
- **Persistence & idempotency**: SQLAlchemy 2.0 `SqlExecutionLedger` (SQLite WAL + PostgreSQL-ready unique constraints), `IdempotencyGuard` with atomic claim, payload-hash conflict detection, cached receipt replay, status lookup reconciliation, `IN_PROGRESS` ownership protection, and intentional-duplicate handling.
- **Retry engine**: deterministic `classify_failure()`, full-jitter exponential backoff, `RetryBudget`, `CircuitBreaker`, and 5 comparable strategies (`naive_retry`, `fixed_retry`, `exponential_backoff`, `idempotency_recovery`, `agent_assisted_recovery`).
- **Execution tracking & agents**: `redact_mapping()` and `StructuredAuditLogger` (DB + JSONL), deterministic live `PermissionPolicy`, `BoundedAgent` with approval pauses/resumes mirroring parallel-interrupt replay safety, `DeterministicMockPlanner`, and optional `OllamaPlanner` degrading cleanly when offline.
- **Benchmarking & reporting**: real oracle-verified runner measuring duplicate rate, recovery rate, missing operations, false success claims, latency (p50/p95), tool call counts, human intervention rate, CPU time, and `tracemalloc` peak memory; JSON/CSV/Markdown reporters and baseline diffing (`examples/baseline_report.json`).
- **CLI & REST API**: Typer + Rich CLI (`init`, `simulate`, `run`, `benchmark`, `report`, `inspect`, `doctor`, `gate`) and documented FastAPI service with `/health`, `/ready`, simulations, experiments, comparisons, executions, and reports.
- **CI/CD & GitHub integration**: composite `.github/actions/reliability-gate`, workflows for CI (Python 3.12 + PostgreSQL service + dashboard), Docker build/smoke test, MkDocs strict build + Pages deploy, tag-triggered draft releases with gated PyPI Trusted Publishing, and Dependabot.
- **Documentation & assets**: MkDocs Material site with architecture, failure taxonomy, external API limits, CLI/API docs, ADRs `0001`–`0003`, `.agents/skills/` maintenance playbooks, original SVG logo, and animated lost-response diagram.
- **Dashboard**: React + TypeScript + Vite workbench with live FastAPI integration, light/dark modes, empty/loading/error states, scenario runner, execution timeline, and report preview.
- **Docker & Compose**: multi-stage non-root Dockerfile and `compose.yaml` (API + PostgreSQL + opt-in `ollama` profile).

### Verified Locally
- Python `3.12.16`: `uv run pytest` (25 passed, 86.97% coverage), `uv run ruff check .` (0 errors), `uv run ruff format --check .`, `uv run mypy` (0 errors across 42 files), `uv run mkdocs build --strict`, `python -m build`, and `twine check dist/*`.
- Note: PostgreSQL live service tests, Docker image build, and live Ollama inference require local/CI Docker or Ollama daemons and are configured in GitHub Actions.
