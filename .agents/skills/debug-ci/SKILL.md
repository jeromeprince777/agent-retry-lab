---
name: debug-ci
description: Diagnose and fix GitHub Actions CI failures in Agent Retry Lab without bypassing checks.
---

# Debug CI Failures

1. Inspect failing run logs via `gh run view <run-id> --log-failed`.
2. Reproduce locally with exact CI commands:
   - `uv run ruff check .`
   - `uv run ruff format --check .`
   - `uv run mypy`
   - `uv run pytest --cov=agent_retry_lab --cov-fail-under=80`
   - `uv run mkdocs build --strict`
   - `cd dashboard && npm run typecheck && npm test && npm run build`
3. Fix root cause rather than silencing warnings, skipping tests, or lowering thresholds.
4. Re-run the full relevant check suite and push to the same PR branch.
