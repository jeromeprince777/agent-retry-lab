# Agent Retry Lab

Agent Retry Lab is a deterministic reliability testing framework for AI agents. It reproduces pre-execution failures, post-commit lost responses / worker crashes, and post-execution corrupted payloads in isolated synthetic environments, verifies real side effects through a separate oracle database, and compares recovery strategies quantitatively.

## Core Properties

- **Zero paid API keys required** for core simulations, benchmarks, and CI checks.
- **Safety enforced outside the model**: permissions, idempotency, retry limits, budgets, and circuit breakers live in deterministic Python code.
- **Independent side-effect oracle**: distinguishes what the agent claimed happened from what the synthetic target system actually committed.
- **Honest external API modeling**: explicitly tests APIs without server idempotency or status lookup endpoints.

## Quick Start

```powershell
uv sync --extra dev --extra cli --extra api
uv run agent-retry-lab simulate --scenario attach_file_lost_response --strategy naive_retry
uv run agent-retry-lab simulate --scenario attach_file_lost_response --strategy idempotency_recovery
uv run agent-retry-lab benchmark --output-dir reports
```
