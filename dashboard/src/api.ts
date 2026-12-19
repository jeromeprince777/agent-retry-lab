import type {
  ExecutionsPayload,
  ExperimentRecord,
  ScenarioMeta,
  ScenarioResult,
} from "./types";

const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });
  if (!resp.ok) {
    const detail = await resp.text();
    throw new Error(`HTTP ${resp.status}: ${detail || resp.statusText}`);
  }
  return (await resp.json()) as T;
}

export function fetchExperiments(): Promise<ExperimentRecord[]> {
  return requestJson<ExperimentRecord[]>("/api/v1/experiments");
}

export function runExperiment(name: string, seed: number): Promise<ExperimentRecord> {
  return requestJson<ExperimentRecord>("/api/v1/experiments", {
    method: "POST",
    body: JSON.stringify({ name, seed }),
  });
}

export function fetchScenarios(): Promise<ScenarioMeta[]> {
  return requestJson<ScenarioMeta[]>("/api/v1/scenarios");
}

export function runSimulation(
  scenarioId: string,
  strategy: string,
  seed: number,
): Promise<ScenarioResult> {
  return requestJson<ScenarioResult>("/api/v1/simulations", {
    method: "POST",
    body: JSON.stringify({ scenario_id: scenarioId, strategy, seed }),
  });
}

export function fetchExecutions(): Promise<ExecutionsPayload> {
  return requestJson<ExecutionsPayload>("/api/v1/executions");
}

export async function fetchReportText(
  experimentId: string,
  format: "json" | "csv" | "markdown",
): Promise<string> {
  const resp = await fetch(
    `${API_BASE}/api/v1/reports/${encodeURIComponent(experimentId)}?format=${format}`,
  );
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}: failed to fetch ${format} report`);
  }
  return resp.text();
}
