# Contributing to Agent Retry Lab

Thank you for contributing. This project follows a disciplined issue-driven workflow designed to stay easy to read, test, and learn from.

## Local Setup (Windows PowerShell)

1. Install Git, GitHub CLI (`gh`), and [`uv`](https://docs.astral.sh/uv/).
2. Install Python 3.12 and project development tools:

```powershell
uv python install 3.12
uv sync --extra dev
```

3. Verify the toolchain:

```powershell
uv run pytest
uv run ruff check .
uv run mypy
```

## Issue-to-Merge Workflow

Every code or documentation change maps to a GitHub issue:

1. Read the issue and confirm its acceptance criteria.
2. Sync your local `main` branch:
   ```powershell
   git status
   git fetch origin
   git switch main
   git pull --ff-only origin main
   ```
3. Create a branch using the actual GitHub issue number:
   ```powershell
   git switch -c feat/12-short-description
   ```
4. Write a failing test where applicable, implement the minimal fix or feature, and run `pytest`, `ruff`, and `mypy`.
5. Review `git diff`, stage only relevant files, and commit using Conventional Commits:
   - `feat:` new functionality
   - `fix:` bug fix
   - `test:` tests or fixtures
   - `docs:` documentation
   - `ci:` GitHub Actions or automation
   - `refactor:` behavior-preserving code cleanup
   - `perf:` performance improvement
   - `chore:` scaffolding or maintenance
6. Push the branch and open a Pull Request referencing `Fixes #<NUMBER>`.
7. Wait for CI checks to pass, address review comments, merge, delete the feature branch, and pull `main`.

## Code Standards

- Target Python 3.12+ with strict `mypy` type annotations.
- Keep functions focused, small, and free of speculative abstractions.
- Never hardcode credentials or commit `.env` or local `*.db` files.
- Keep core tests deterministic (seeded randomness and injectable clocks) and independent of paid APIs.
- All experiments must run against isolated environments and synthetic data only.

## Reporting Bugs and Proposals

Open an issue with minimal reproduction steps, expected vs. actual behavior, and whether the issue involves pre-execution, post-commit lost-response, or post-execution corruption faults.
