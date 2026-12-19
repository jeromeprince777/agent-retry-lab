"""Optional local Ollama planner adapter with strict schema validation.

Degrades cleanly with ``OllamaUnavailableError`` when Ollama or ``httpx`` is
absent. Safety rules (permissions, retries, idempotency) remain outside the LLM.
"""

import json
import os
from typing import Any

from pydantic import ValidationError

from agent_retry_lab.agents.runtime import AgentPlannedAction
from agent_retry_lab.domain.errors import OllamaUnavailableError


class OllamaPlanner:
    """Local inference planner communicating with Ollama's HTTP generate API."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        model: str | None = None,
        timeout_seconds: float = 10.0,
        http_client: Any | None = None,
    ) -> None:
        self.base_url = (
            base_url
            or os.getenv("AGENT_RETRY_LAB_OLLAMA_BASE_URL", "http://localhost:11434")
        ).rstrip("/")
        self.model = model or os.getenv("AGENT_RETRY_LAB_OLLAMA_MODEL", "llama3.2")
        self.timeout_seconds = timeout_seconds
        self._http_client = http_client

    async def is_available(self) -> bool:
        try:
            import httpx
        except ImportError:
            return False
        client: Any = self._http_client
        owns = client is None
        if owns:
            client = httpx.AsyncClient(timeout=2.0)
        try:
            resp = await client.get(f"{self.base_url}/api/tags")
            return bool(resp.status_code == 200)
        except Exception:
            return False
        finally:
            if owns:
                await client.aclose()

    async def plan(
        self,
        *,
        task_description: str,
        available_tools: list[str],
        evidence: dict[str, Any],
    ) -> AgentPlannedAction:
        try:
            import httpx
        except ImportError as exc:
            raise OllamaUnavailableError(
                "Optional dependency 'httpx' is not installed. "
                "Install with: uv sync --extra ollama"
            ) from exc

        prompt = (
            "Respond ONLY with valid JSON matching "
            '{"action":"call_tool|request_human_review|finish",'
            '"tool_name":"...","summary":"..."}.\n'
            f"Task: {task_description}\n"
            f"Allowed tools: {available_tools}\n"
            f"Evidence: {json.dumps(evidence, sort_keys=True)}"
        )

        client: Any = self._http_client
        owns = client is None
        if owns:
            client = httpx.AsyncClient(timeout=self.timeout_seconds)
        try:
            resp = await client.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "format": "json",
                    "stream": False,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            raw_text = data.get("response", "")
            parsed = json.loads(raw_text)
            return AgentPlannedAction.model_validate(parsed)
        except (
            httpx.HTTPError,
            json.JSONDecodeError,
            ValidationError,
            KeyError,
        ) as exc:
            raise OllamaUnavailableError(
                f"Ollama planner failed ({self.base_url}, model={self.model}): {exc}"
            ) from exc
        finally:
            if owns:
                await client.aclose()
