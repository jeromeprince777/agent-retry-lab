import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";

afterEach(() => {
  vi.restoreAllMocks();
});

function mockFetch(handlers: Record<string, unknown>) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    for (const [key, value] of Object.entries(handlers)) {
      if (url.includes(key)) {
        return new Response(JSON.stringify(value), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
    }
    return new Response("Not found", { status: 404 });
  });
}

describe("Dashboard App", () => {
  it("renders empty state honestly when no experiments exist", async () => {
    mockFetch({
      "/api/v1/experiments": [],
      "/api/v1/scenarios": [],
      "/api/v1/executions": { attempts: [], audit_events: [] },
    });

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText("No benchmark experiments yet")).toBeInTheDocument();
    });
  });

  it("renders measured experiment data and toggles dark mode", async () => {
    mockFetch({
      "/api/v1/experiments": [
        {
          experiment_id: "exp-42-test",
          name: "baseline",
          seed: 42,
          status: "completed",
          has_regressions: false,
          created_at: "2026-12-19T12:00:00Z",
          report: {
            schema_version: "1.0",
            experiment_id: "exp-42-test",
            package_version: "0.1.0.dev0",
            python_version: "3.12.16",
            seed: 42,
            generated_at: "2026-12-19T12:00:00Z",
            scenarios: ["attach_file_lost_response"],
            summaries: [
              {
                strategy: "naive_retry",
                scenarios_run: 1,
                duplicate_operation_rate: 1.0,
                successful_recovery_rate: 0.0,
                missing_operation_rate: 0.0,
                incorrect_success_claim_rate: 1.0,
                human_intervention_rate: 0.0,
                mean_tool_calls: 2.0,
                latency_p50_ms: 1.0,
                latency_p95_ms: 1.0,
                total_cpu_time_ms: 1.0,
                max_peak_memory_kb: 10.0,
                total_duplicates: 1,
                total_missing: 0,
              },
            ],
            results: [],
          },
        },
      ],
      "/api/v1/scenarios": [],
      "/api/v1/executions": { attempts: [], audit_events: [] },
    });

    render(<App />);
    await waitFor(() => {
      expect(
        screen.getByText("Which strategies recover safely without duplicate writes?"),
      ).toBeInTheDocument();
    });

    const toggle = screen.getByRole("button", { name: /switch to dark mode/i });
    fireEvent.click(toggle);
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("shows actionable error state when backend API fails", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("Connection refused"));
    render(<App />);
    await waitFor(() => {
      expect(screen.getByText("Backend API request failed")).toBeInTheDocument();
    });
    expect(screen.getByText("Connection refused")).toBeInTheDocument();
  });

  it("renders redacted audit events in the execution timeline tab", async () => {
    mockFetch({
      "/api/v1/experiments": [],
      "/api/v1/scenarios": [],
      "/api/v1/executions": {
        attempts: [],
        audit_events: [
          {
            id: 1,
            session_id: "sim-attach_file_lost_response-42",
            operation_id: null,
            event_type: "simulation_completed",
            tool_name: "attach_file",
            attempt_number: 2,
            fault_type: null,
            decision: "retry_with_backoff",
            outcome: "succeeded",
            duration_ms: 12.34,
            payload: { duplicate_side_effects: 1 },
            created_at: "2026-12-21T16:00:00Z",
          },
        ],
      },
    });

    render(<App />);
    await waitFor(() => {
      expect(screen.getByText("No benchmark experiments yet")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole("button", { name: /execution timeline/i }));
    await waitFor(() => {
      expect(screen.getByText("simulation_completed")).toBeInTheDocument();
    });
    expect(
      screen.getByText("sim-attach_file_lost_response-42"),
    ).toBeInTheDocument();
  });
});
