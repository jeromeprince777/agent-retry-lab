export interface StrategySummary {
  strategy: string;
  scenarios_run: number;
  duplicate_operation_rate: number;
  successful_recovery_rate: number;
  missing_operation_rate: number;
  incorrect_success_claim_rate: number;
  human_intervention_rate: number;
  mean_tool_calls: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  total_cpu_time_ms: number;
  max_peak_memory_kb: number;
  total_duplicates: number;
  total_missing: number;
}

export interface ScenarioResult {
  scenario_id: string;
  strategy: string;
  expected_side_effects: number;
  actual_side_effects: number;
  duplicate_side_effects: number;
  missing_side_effects: number;
  incorrect_success_claim: boolean;
  recovered: boolean;
  human_intervention: boolean;
  tool_calls_sent: number;
  attempts: number;
  final_status: string;
  decision: string;
  latency_ms: number;
  cpu_time_ms: number;
  peak_memory_kb: number;
  error_message: string | null;
}

export interface BenchmarkReport {
  schema_version: string;
  experiment_id: string;
  package_version: string;
  python_version: string;
  seed: number;
  generated_at: string;
  scenarios: string[];
  summaries: StrategySummary[];
  results: ScenarioResult[];
}

export interface ExperimentRecord {
  experiment_id: string;
  name: string;
  seed: number;
  status: string;
  has_regressions: boolean;
  report: BenchmarkReport;
  created_at: string;
}

export interface ScenarioMeta {
  scenario_id: string;
  title: string;
  description: string;
  hypothesis: string;
  supports_server_idempotency: boolean;
  supports_status_lookup: boolean;
  logical_calls: number;
  reference: string | null;
}

export interface ExecutionAttempt {
  id: number;
  operation_id: string;
  session_id: string;
  attempt_number: number;
  fault_type: string | null;
  decision: string;
  outcome: string;
  duration_ms: number;
  error_message: string | null;
  created_at: string;
}

export interface AuditEvent {
  id: number;
  session_id: string;
  operation_id: string | null;
  event_type: string;
  tool_name: string | null;
  attempt_number: number | null;
  fault_type: string | null;
  decision: string | null;
  outcome: string | null;
  duration_ms: number;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface ExecutionsPayload {
  attempts: ExecutionAttempt[];
  audit_events: AuditEvent[];
}
