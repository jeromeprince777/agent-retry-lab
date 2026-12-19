## Summary

<!-- Briefly describe the change and why it is needed. -->

Fixes #

## Engineering Checks

- [ ] Change is scoped to a single GitHub issue
- [ ] Safety invariants (idempotency, retry limits, permissions, DB boundaries) remain in deterministic Python code
- [ ] No secrets, `.env`, local `*.db`, or fabricated results committed
- [ ] Tests cover normal path, edge cases, and failure/recovery behavior where applicable
- [ ] Documentation updated alongside code changes

## Verification Run

Paste the commands run and actual results:

- `uv run pytest`:
- `uv run ruff check .`:
- `uv run ruff format --check .`:
- `uv run mypy`:
