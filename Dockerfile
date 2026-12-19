FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir ".[cli,api,ollama,postgres]"

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AGENT_RETRY_LAB_DB_URL=sqlite:////data/agent_retry_lab.db

RUN groupadd --system app && useradd --system --gid app app \
    && mkdir -p /data && chown app:app /data

WORKDIR /app
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin/agent-retry-lab /usr/local/bin/agent-retry-lab
COPY --from=builder /usr/local/bin/uvicorn /usr/local/bin/uvicorn

USER app
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

CMD ["uvicorn", "agent_retry_lab.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
