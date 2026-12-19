import type { StrategySummary } from "../types";

interface StrategyChartProps {
  summaries: StrategySummary[];
}

export function StrategyChart({ summaries }: StrategyChartProps) {
  return (
    <section className="panel" aria-labelledby="chart-heading">
      <div className="panel-header">
        <h2 id="chart-heading">
          Which strategies recover safely without duplicate writes?
        </h2>
        <span className="legend">
          <span className="legend-item">
            <span className="swatch swatch-ok" aria-hidden="true" />
            Recovery rate
          </span>
          <span className="legend-item">
            <span className="swatch swatch-bad" aria-hidden="true" />
            Duplicate rate
          </span>
        </span>
      </div>
      <div className="bar-list">
        {summaries.map((row) => {
          const recPct = Math.round(row.successful_recovery_rate * 100);
          const dupPct = Math.round(row.duplicate_operation_rate * 100);
          return (
            <div className="bar-group" key={row.strategy}>
              <div className="bar-meta">
                <code className="strategy-name">{row.strategy}</code>
                <span className="bar-values">
                  {recPct}% recovered | {dupPct}% duplicates ({row.total_duplicates}{" "}
                  extra rows) | {row.mean_tool_calls.toFixed(2)} avg calls
                </span>
              </div>
              <div className="track" role="img" aria-label={`${row.strategy}: ${recPct}% recovered`}>
                <div
                  className="fill fill-ok"
                  style={{ width: `${Math.max(0, Math.min(100, recPct))}%` }}
                />
              </div>
              <div className="track track-slim" role="img" aria-label={`${row.strategy}: ${dupPct}% duplicate rate`}>
                <div
                  className="fill fill-bad"
                  style={{ width: `${Math.max(0, Math.min(100, dupPct))}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
