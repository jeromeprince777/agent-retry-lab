# Agent Instructions — Agent Retry Lab

## Project Purpose

Agent Retry Lab simulates AI agent tool failures (pre-execution errors, post-commit lost responses / crashes, and post-execution corrupted payloads), detects duplicate side effects via an independent target oracle, and evaluates recovery strategies.

## Non-Negotiable Architecture Rules

1. **Zero paid API keys**: core tests, simulations, and CI checks must run offline with deterministic seeded behavior and SQLite. Optional integrations (PostgreSQL, Ollama) must degrade cleanly when absent.
2. **Safety outside the model**: permissions, idempotency enforcement, retry limits, retry budgets, circuit breakers, and transaction boundaries live in deterministic Python code — never in prompts.
3. **Separate ledger from oracle**: keep the harness execution ledger separate from the synthetic target tool's committed side-effect store so state bugs cannot hide duplicate writes.
4. **Minimal dependencies**: add packages to `pyproject.toml` only in the issue that actually uses them.
5. **No fake evidence**: never fabricate benchmark data, skip failing tests silently, or claim checks passed without running them.

## Development Workflow

- Work strictly one GitHub issue per branch and Pull Request (`<type>/<issue-number>-<slug>`).
- Use Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `ci:`, `refactor:`, `perf:`, `chore:`).
- Link PRs with `Fixes #<NUMBER>`.
- Never force-push to `main` or bypass failing CI checks.
- Do not commit secrets, `.env`, local SQLite `*.db` files, or generated reports.
- Do not publish packages or deploy paid infrastructure without explicit authorization.

## Verification Commands

```powershell
uv sync --extra dev --extra cli --extra api --extra docs
uv run pytest --cov=agent_retry_lab --cov-fail-under=80
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run mkdocs build --strict
uv run agent-retry-lab gate --seed 42 --baseline examples/baseline_report.json
```

Dashboard checks (inside `dashboard/`):

```powershell
npm.cmd ci
npm.cmd run typecheck
npm.cmd test
npm.cmd run build
```

## Layout

- `src/agent_retry_lab/` — library source (PEP 561 typed `src/` layout)
- `tests/unit/` — fast deterministic unit tests
- `tests/integration/` — multi-component, restart, CLI, API, and database tests
- `tests/concurrency/` — race-condition and duplicate-execution tests
- `dashboard/` — React + TypeScript dashboard connected to the FastAPI backend
- `docs/` — MkDocs documentation and ADRs
- `.agents/skills/` — reusable repository workflow playbooks
