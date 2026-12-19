---
name: implement-issue
description: Implement one Agent Retry Lab GitHub issue cleanly on its own branch following repo invariants.
---

# Implement GitHub Issue

1. Read the assigned GitHub issue and list every acceptance criterion.
2. Check repository state: `git status`, `git fetch origin`, `git switch main`, `git pull --ff-only origin main`.
3. Create branch `<type>/<issue-number>-<short-slug>`.
4. Write a failing deterministic test first where applicable.
5. Implement the minimal typed change keeping:
   - Safety invariants (idempotency, retry limits, permissions, DB boundaries) outside the LLM.
   - Execution ledger separate from the synthetic target oracle.
   - Zero paid API keys required for core tests.
6. Run `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, and `uv run pytest`.
7. Inspect `git diff`, commit with Conventional Commits, push, and open a PR with `Fixes #<NUMBER>`.
