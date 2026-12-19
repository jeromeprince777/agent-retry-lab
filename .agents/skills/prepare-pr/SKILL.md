---
name: prepare-pr
description: Stage, verify, commit, push, and open a compliant Pull Request in Agent Retry Lab.
---

# Prepare Pull Request

1. Confirm `git status` shows only files belonging to the single target issue.
2. Confirm `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, and `uv run pytest` all pass.
3. Stage selectively (`git add <paths>`) and commit using Conventional Commits.
4. Push the branch (`git push -u origin <branch>`).
5. Create the PR via `gh pr create` with:
   - Concise summary and verification output actually run.
   - `Fixes #<NUMBER>` referencing the real GitHub issue.
6. Wait for all required CI checks to turn green before merging.
