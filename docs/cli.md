# CLI Reference

Install CLI dependencies with `uv sync --extra cli`, then invoke `agent-retry-lab`:

| Command | Purpose |
| :--- | :--- |
| `agent-retry-lab init [--db-url URL] [--json]` | Create the local execution ledger schema. |
| `agent-retry-lab simulate [-s SCENARIO] [--strategy STRAT] [--seed N] [--json]` | Run a single scenario against fresh isolated SQLite databases. |
| `agent-retry-lab run [--strategy STRAT] [--seed N] [--db-url URL] [--json]` | Run all scenarios for one strategy and persist the experiment. |
| `agent-retry-lab benchmark [--seed N] [-o DIR] [--db-url URL] [--json]` | Compare all 5 strategies and write JSON, CSV, and Markdown reports. |
| `agent-retry-lab report -i REPORT.json [-f json\|csv\|markdown]` | Re-render a saved benchmark JSON artifact. |
| `agent-retry-lab inspect [--db-url URL] [--session-id ID] [--limit N] [--json]` | Inspect stored experiments, attempts, and redacted audit events. |
| `agent-retry-lab doctor [--json]` | Verify Python, SQLite, ledger URL, Postgres env var, and optional Ollama. |
| `agent-retry-lab gate [--seed N] [--baseline FILE] [--summary-file FILE] ...` | Run deterministic CI regression gate and exit non-zero on violations. |
