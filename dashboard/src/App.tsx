import { useCallback, useEffect, useState } from "react";
import {
  fetchExecutions,
  fetchExperiments,
  fetchReportText,
  fetchScenarios,
  runExperiment,
  runSimulation,
} from "./api";
import { StrategyChart } from "./components/StrategyChart";
import type {
  ExecutionsPayload,
  ExperimentRecord,
  ScenarioMeta,
  ScenarioResult,
} from "./types";

type TabId = "overview" | "scenarios" | "timeline" | "reports";
type ReportFmt = "markdown" | "json" | "csv";

const STRATEGIES = [
  "naive_retry",
  "fixed_retry",
  "exponential_backoff",
  "idempotency_recovery",
  "agent_assisted_recovery",
];

function getInitialTheme(): "light" | "dark" {
  try {
    const saved = localStorage.getItem("arl-theme");
    if (saved === "light" || saved === "dark") {
      return saved;
    }
  } catch {
    // Ignore storage access errors in restricted browsers.
  }
  return "light";
}

export function App() {
  const [theme, setTheme] = useState<"light" | "dark">(getInitialTheme);
  const [tab, setTab] = useState<TabId>("overview");
  const [experiments, setExperiments] = useState<ExperimentRecord[]>([]);
  const [selectedExpId, setSelectedExpId] = useState<string>("");
  const [scenarios, setScenarios] = useState<ScenarioMeta[]>([]);
  const [executions, setExecutions] = useState<ExecutionsPayload>({
    attempts: [],
    audit_events: [],
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  const [simScenario, setSimScenario] = useState("attach_file_lost_response");
  const [simStrategy, setSimStrategy] = useState("naive_retry");
  const [simResult, setSimResult] = useState<ScenarioResult | null>(null);
  const [simBusy, setSimBusy] = useState(false);

  const [reportFmt, setReportFmt] = useState<ReportFmt>("markdown");
  const [reportText, setReportText] = useState("");
  const [reportError, setReportError] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("arl-theme", theme);
    } catch {
      // Ignore storage errors.
    }
  }, [theme]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [expData, scenData, execData] = await Promise.all([
        fetchExperiments(),
        fetchScenarios(),
        fetchExecutions(),
      ]);
      setExperiments(expData);
      setScenarios(scenData);
      setExecutions(execData);
      setSelectedExpId((prev) =>
        prev && expData.some((e) => e.experiment_id === prev)
          ? prev
          : expData[0]?.experiment_id ?? "",
      );
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to reach the Agent Retry Lab API.",
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const selectedExp = experiments.find((e) => e.experiment_id === selectedExpId);

  useEffect(() => {
    if (tab !== "reports" || !selectedExpId) {
      return;
    }
    let cancelled = false;
    setReportError(null);
    fetchReportText(selectedExpId, reportFmt)
      .then((text) => {
        if (!cancelled) {
          setReportText(text);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setReportError(err instanceof Error ? err.message : "Report load failed");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [tab, selectedExpId, reportFmt]);

  async function handleRunExperiment() {
    setRunning(true);
    setError(null);
    try {
      const created = await runExperiment(`dashboard-run-${Date.now()}`, 42);
      setExperiments((prev) => [created, ...prev]);
      setSelectedExpId(created.experiment_id);
      const execData = await fetchExecutions();
      setExecutions(execData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to run experiment");
    } finally {
      setRunning(false);
    }
  }

  async function handleRunSimulation(evt: React.FormEvent) {
    evt.preventDefault();
    setSimBusy(true);
    setError(null);
    try {
      const result = await runSimulation(simScenario, simStrategy, 42);
      setSimResult(result);
      const execData = await fetchExecutions();
      setExecutions(execData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Simulation failed");
    } finally {
      setSimBusy(false);
    }
  }

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <h1>Agent Retry Lab</h1>
          <p className="subtitle">
            Fault simulation, duplicate detection, and recovery benchmarks
          </p>
        </div>
        <div className="topbar-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void handleRunExperiment()}
            disabled={running}
          >
            {running ? "Running benchmark..." : "Run benchmark"}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => setTheme((t) => (t === "light" ? "dark" : "light"))}
            aria-label={`Switch to ${theme === "light" ? "dark" : "light"} mode`}
          >
            {theme === "light" ? "Dark mode" : "Light mode"}
          </button>
        </div>
      </header>

      <nav className="tabs" aria-label="Dashboard sections">
        {(
          [
            ["overview", "Overview"],
            ["scenarios", "Scenarios"],
            ["timeline", "Execution timeline"],
            ["reports", "Reports"],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={`tab ${tab === id ? "tab-active" : ""}`}
            aria-current={tab === id ? "page" : undefined}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </nav>

      <main className="content">
        {loading && (
          <section className="state-box" role="status">
            <h2>Loading live backend data</h2>
            <p>Fetching experiments, scenarios, and execution records from the API.</p>
          </section>
        )}

        {!loading && error && (
          <section className="state-box state-error" role="alert">
            <h2>Backend API request failed</h2>
            <p>{error}</p>
            <p className="hint">
              Start the FastAPI service with{" "}
              <code>uv run uvicorn agent_retry_lab.api.app:app --port 8000</code> and
              retry.
            </p>
            <button type="button" className="btn" onClick={() => void loadAll()}>
              Retry connection
            </button>
          </section>
        )}

        {!loading && !error && tab === "overview" && (
          <>
            {experiments.length === 0 ? (
              <section className="state-box">
                <h2>No benchmark experiments yet</h2>
                <p>
                  This view shows measured oracle results only. Run your first
                  deterministic benchmark to compare all five recovery strategies.
                </p>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => void handleRunExperiment()}
                  disabled={running}
                >
                  {running ? "Running benchmark..." : "Run first benchmark"}
                </button>
              </section>
            ) : (
              <>
                <section className="toolbar">
                  <label htmlFor="exp-select">Experiment run</label>
                  <select
                    id="exp-select"
                    value={selectedExpId}
                    onChange={(e) => setSelectedExpId(e.target.value)}
                  >
                    {experiments.map((exp) => (
                      <option key={exp.experiment_id} value={exp.experiment_id}>
                        {exp.name} ({exp.experiment_id}, seed {exp.seed})
                      </option>
                    ))}
                  </select>
                </section>

                {selectedExp && (
                  <>
                    <StrategyChart summaries={selectedExp.report.summaries} />

                    <section className="panel" aria-labelledby="detail-heading">
                      <div className="panel-header">
                        <h2 id="detail-heading">Measured strategy metrics</h2>
                        <span className="meta">
                          Seed {selectedExp.report.seed} | Python{" "}
                          {selectedExp.report.python_version} |{" "}
                          {selectedExp.report.scenarios.length} scenarios
                        </span>
                      </div>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Strategy</th>
                              <th>Recovery</th>
                              <th>Duplicates</th>
                              <th>Missing</th>
                              <th>False success</th>
                              <th>Human review</th>
                              <th>Avg calls</th>
                              <th>p95 ms</th>
                            </tr>
                          </thead>
                          <tbody>
                            {selectedExp.report.summaries.map((s) => (
                              <tr key={s.strategy}>
                                <td>
                                  <code>{s.strategy}</code>
                                </td>
                                <td>{(s.successful_recovery_rate * 100).toFixed(1)}%</td>
                                <td className={s.total_duplicates > 0 ? "num-bad" : ""}>
                                  {(s.duplicate_operation_rate * 100).toFixed(1)}% (
                                  {s.total_duplicates})
                                </td>
                                <td>{(s.missing_operation_rate * 100).toFixed(1)}%</td>
                                <td>
                                  {(s.incorrect_success_claim_rate * 100).toFixed(1)}%
                                </td>
                                <td>{(s.human_intervention_rate * 100).toFixed(1)}%</td>
                                <td>{s.mean_tool_calls.toFixed(2)}</td>
                                <td>{s.latency_p95_ms.toFixed(2)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </section>
                  </>
                )}
              </>
            )}
          </>
        )}

        {!loading && !error && tab === "scenarios" && (
          <section className="panel">
            <div className="panel-header">
              <h2>Run a controlled scenario simulation</h2>
            </div>
            <form className="sim-form" onSubmit={(e) => void handleRunSimulation(e)}>
              <div className="field">
                <label htmlFor="sim-scenario">Scenario</label>
                <select
                  id="sim-scenario"
                  value={simScenario}
                  onChange={(e) => setSimScenario(e.target.value)}
                >
                  {scenarios.map((sc) => (
                    <option key={sc.scenario_id} value={sc.scenario_id}>
                      {sc.title} ({sc.scenario_id})
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="sim-strategy">Strategy</label>
                <select
                  id="sim-strategy"
                  value={simStrategy}
                  onChange={(e) => setSimStrategy(e.target.value)}
                >
                  {STRATEGIES.map((st) => (
                    <option key={st} value={st}>
                      {st}
                    </option>
                  ))}
                </select>
              </div>
              <button type="submit" className="btn btn-primary" disabled={simBusy}>
                {simBusy ? "Simulating..." : "Run simulation"}
              </button>
            </form>

            {simResult && (
              <div className="sim-result" role="status">
                <p>
                  <strong>{simResult.scenario_id}</strong> with{" "}
                  <code>{simResult.strategy}</code>: expected{" "}
                  {simResult.expected_side_effects}, oracle recorded{" "}
                  <strong>{simResult.actual_side_effects}</strong> (duplicates:{" "}
                  {simResult.duplicate_side_effects}, false success:{" "}
                  {String(simResult.incorrect_success_claim)}, decision:{" "}
                  <code>{simResult.decision}</code>).
                </p>
              </div>
            )}

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Scenario</th>
                    <th>Hypothesis</th>
                    <th>Server idempotency</th>
                    <th>Status lookup</th>
                  </tr>
                </thead>
                <tbody>
                  {scenarios.map((sc) => (
                    <tr key={sc.scenario_id}>
                      <td>
                        <div>
                          <code>{sc.scenario_id}</code>
                        </div>
                        <small>{sc.title}</small>
                      </td>
                      <td>{sc.hypothesis}</td>
                      <td>{sc.supports_server_idempotency ? "Yes" : "No"}</td>
                      <td>{sc.supports_status_lookup ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {!loading && !error && tab === "timeline" && (
          <section className="panel">
            <div className="panel-header">
              <h2>Execution attempts and redacted audit trail</h2>
              <span className="meta">
                {executions.attempts.length} attempts |{" "}
                {executions.audit_events.length} audit events
              </span>
            </div>
            {executions.attempts.length === 0 &&
            executions.audit_events.length === 0 ? (
              <div className="inline-empty">
                <p>
                  No persisted ledger attempts yet. Run a benchmark or CLI{" "}
                  <code>agent-retry-lab run</code> command to populate execution
                  history.
                </p>
              </div>
            ) : (
              <>
                {executions.attempts.length > 0 && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Operation</th>
                          <th>Attempt</th>
                          <th>Fault</th>
                          <th>Decision</th>
                          <th>Outcome</th>
                          <th>Duration ms</th>
                        </tr>
                      </thead>
                      <tbody>
                        {executions.attempts.map((a) => (
                          <tr key={a.id}>
                            <td>
                              <code>{a.operation_id}</code>
                            </td>
                            <td>{a.attempt_number}</td>
                            <td>{a.fault_type ?? "none"}</td>
                            <td>
                              <code>{a.decision}</code>
                            </td>
                            <td>{a.outcome}</td>
                            <td>{a.duration_ms.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                {executions.audit_events.length > 0 && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Event</th>
                          <th>Session</th>
                          <th>Decision</th>
                          <th>Outcome</th>
                          <th>Duration ms</th>
                        </tr>
                      </thead>
                      <tbody>
                        {executions.audit_events.map((ev) => (
                          <tr key={ev.id}>
                            <td>
                              <code>{ev.event_type}</code>
                            </td>
                            <td>
                              <code>{ev.session_id}</code>
                            </td>
                            <td>
                              <code>{ev.decision ?? "n/a"}</code>
                            </td>
                            <td>{ev.outcome ?? "n/a"}</td>
                            <td>{ev.duration_ms.toFixed(2)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </section>
        )}

        {!loading && !error && tab === "reports" && (
          <section className="panel">
            <div className="panel-header">
              <h2>Generated report preview</h2>
              <div className="format-controls">
                {(["markdown", "json", "csv"] as const).map((fmt) => (
                  <button
                    key={fmt}
                    type="button"
                    className={`btn ${reportFmt === fmt ? "btn-active" : ""}`}
                    onClick={() => setReportFmt(fmt)}
                  >
                    {fmt.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
            {!selectedExp ? (
              <div className="inline-empty">
                <p>Select or run an experiment on the Overview tab to inspect reports.</p>
              </div>
            ) : reportError ? (
              <p className="num-bad">{reportError}</p>
            ) : (
              <pre className="report-pre">{reportText}</pre>
            )}
          </section>
        )}
      </main>
    </div>
  );
}
