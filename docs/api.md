# REST API Reference

Install API dependencies with `uv sync --extra api` and run:

```powershell
uv run uvicorn agent_retry_lab.api.app:app --reload --port 8000
```

Interactive OpenAPI docs are served at `http://localhost:8000/docs`.

## Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Liveness check returning package version. |
| `GET` | `/ready` | Readiness check verifying ledger connectivity. |
| `GET` | `/api/v1/scenarios` | List built-in failure scenarios and hypotheses. |
| `POST` | `/api/v1/simulations` | Execute one scenario/strategy simulation immediately. |
| `POST` | `/api/v1/experiments` | Run and persist a benchmark experiment. |
| `GET` | `/api/v1/experiments` | List persisted experiments. |
| `GET` | `/api/v1/experiments/{experiment_id}` | Fetch one experiment with full measured results. |
| `POST` | `/api/v1/benchmarks/compare` | Compare strategies and persist the report. |
| `GET` | `/api/v1/executions` | Inspect execution attempts and redacted audit events. |
| `GET` | `/api/v1/reports/{experiment_id}?format=json\|csv\|markdown` | Download rendered benchmark reports. |
