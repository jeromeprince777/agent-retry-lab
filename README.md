<p align="center">
  <img src="assets/logo.svg" alt="Agent Retry Lab logo" width="360" />
</p>

<p align="center">
  A reliability testing framework for AI agents that simulates tool failures, detects duplicate operations, and evaluates recovery strategies across agentic workflows.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12%2B-0f766e" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/license-MIT-334155" alt="MIT License" />
  <img src="https://img.shields.io/badge/version-0.1.0-475569" alt="Version 0.1.0" />
  <a href="https://github.com/jeromeprince777/agent-retry-lab/actions"><img src="https://github.com/jeromeprince777/agent-retry-lab/actions/workflows/ci.yml/badge.svg" alt="CI status" /></a>
</p>

---

## The Problem

When an AI agent executes a tool call with side effects (attaching a file, sending an email, calling a webhook, or updating a record), the operation can **commit on the server** while the response is lost due to a network timeout, dropped connection, or worker crash. Retrying that unresolved call blindly creates duplicate side effects while often looking completely successful in workflow state.

This framework reproduces three real failure boundaries identified in [coder/coder#27646](https://github.com/coder/coder/issues/27646), [langchain-ai/langgraph#9106](https://github.com/langchain-ai/langgraph/issues/9106) (fixed in [PR #9315](https://github.com/langchain-ai/langgraph/pull/9315)), and the [AWS Architecture Blog on Bedrock AgentCore resilience testing](https://aws.amazon.com/blogs/architecture/resilience-testing-your-agents-on-amazon-bedrock-agentcore/):

1. **Pre-execution errors** (`timeout`, `network_error`, `service_unavailable`, `validation_error`) before the target tool executes.
2. **Post-commit lost responses / worker crashes** where the side effect persisted durably, yet the caller sees an error or crashes before saving its receipt.
3. **Post-execution corrupted payloads** where HTTP 200 succeeds with missing, truncated, or invalid response fields.

<p align="center">
  <img src="assets/lost-response-demo.svg" alt="Lost response retry creating duplicate writes compared with idempotent reconciliation" width="760" />
</p>

## Architecture

Safety invariants (idempotency keys, payload-hash conflicts, retry limits, retry budgets, circuit breakers, and live tool permissions) run in deterministic Python code outside the language model. The harness execution ledger is stored in a **separate database** from the synthetic target oracle so state bugs can never mask duplicate writes.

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
    Oracle --> Effects[("Oracle Attachments Store")]
    Runner --> Eval["Metrics & Reporters"]
    Ledger --> Eval
    Effects --> Eval
```

## Installation

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/). Core tests run offline with zero paid API keys.

```powershell
uv sync --extra dev --extra cli --extra api
```

Optional extras: `ollama` (`httpx`), `postgres` (`psycopg[binary]`), `docs` (`mkdocs-material`).

## Quick Start

Reproduce the lost-response duplicate-attachment failure:

```powershell
uv run python examples/repro_duplicate_attachment.py
```

Observed output:

```text
Scenario: Lost response after attachment commit
  naive_retry:          expected=1 actual=2 duplicates=1 false_success=True
  idempotency_recovery: expected=1 actual=1 duplicates=0 false_success=False decision=lookup_status
```

## CLI Usage

```powershell
uv run agent-retry-lab init
uv run agent-retry-lab simulate --scenario attach_file_lost_response --strategy naive_retry
uv run agent-retry-lab simulate --scenario attach_file_lost_response --strategy idempotency_recovery
uv run agent-retry-lab run --strategy idempotency_recovery
uv run agent-retry-lab benchmark --seed 42 --output-dir reports
uv run agent-retry-lab report --input examples/baseline_report.json --format markdown
uv run agent-retry-lab inspect
uv run agent-retry-lab doctor
uv run agent-retry-lab gate --seed 42 --baseline examples/baseline_report.json
```

## Python SDK Example

```python
import asyncio
import tempfile
from pathlib import Path

from agent_retry_lab.benchmarks import run_single_scenario
from agent_retry_lab.domain import StrategyName
from agent_retry_lab.simulation import get_scenario


async def main() -> None:
    scenario = get_scenario("attach_file_lost_response", seed=42)
    with tempfile.TemporaryDirectory() as tmp:
        result = await run_single_scenario(
            scenario=scenario,
            strategy=StrategyName.IDEMPOTENCY_RECOVERY,
            work_dir=Path(tmp),
        )
        print(result.model_dump())


asyncio.run(main())
```

## Measured Benchmark Results

Generated directly from `uv run agent-retry-lab benchmark --seed 42` on Python `3.12.16` (stored in [examples/baseline_report.json](examples/baseline_report.json), run ID `exp-42-fa9f57fa`, 10 deterministic scenarios):

| Strategy | Recovery | Duplicate Rate | Missing Rate | False Success | Human Review | Avg Tool Calls |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `naive_retry` | 40.0% | 50.0% | 0.0% | 60.0% | 0.0% | 2.30 |
| `fixed_retry` | 40.0% | 50.0% | 0.0% | 60.0% | 0.0% | 2.30 |
| `exponential_backoff` | 40.0% | 60.0% | 0.0% | 60.0% | 0.0% | 2.40 |
| `idempotency_recovery` | 100.0% | 0.0% | 0.0% | 0.0% | 10.0% | 1.40 |
| `agent_assisted_recovery` | 100.0% | 0.0% | 0.0% | 0.0% | 10.0% | 1.40 |

Notable finding: `naive_retry` and `fixed_retry` accepted a stripped receipt on `attach_file_corrupted_payload` and reported success (`60.0%` false success), while `exponential_backoff` produced a **higher** duplicate rate (`60.0%`) because it caught the schema error and retried a call that had already committed. Both safe strategies reconciled via read-only status lookup (`1` attachment) and escalated the 1/10 scenario lacking idempotency and status lookup (`attach_file_no_lookup_api`) to `human_review_required`.

## REST API & Dashboard

Start the FastAPI backend:

```powershell
uv run uvicorn agent_retry_lab.api.app:app --reload --port 8000
```

OpenAPI docs are available at `http://localhost:8000/docs`.

Start the React + TypeScript dashboard:

```powershell
cd dashboard
npm install
npm run dev
```

Or run API + PostgreSQL (plus opt-in Ollama via `--profile ollama`) using Docker Compose:

```powershell
docker compose up --build
```

## GitHub Actions Integration

```yaml
permissions:
  contents: read

jobs:
  reliability-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/reliability-gate
        with:
          seed: "42"
          baseline: "examples/baseline_report.json"
          max-duplicate-rate: "0.0"
          min-recovery-rate: "1.0"
```

## Documentation

- [Architecture](docs/architecture.md)
- [Failure Taxonomy](docs/failure-taxonomy.md)
- [Idempotency & External API Limits](docs/idempotency-limits.md)
- [CLI Reference](docs/cli.md)
- [REST API Reference](docs/api.md)
- [GitHub Actions Integration](docs/github-integration.md)
- [Architecture Decision Records](docs/adr/0001-separate-ledger-and-oracle.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and [SECURITY.md](SECURITY.md).

## License

Licensed under the [MIT License](LICENSE).
