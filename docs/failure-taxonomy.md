# Failure Taxonomy

Agent Retry Lab models three fault boundaries around every side-effecting tool invocation, grounded in three real-world references:

1. **Pre-execution faults** (`PRE_EXECUTION`): `timeout`, `network_error`, `service_unavailable`, `partial_failure`, `validation_error`.
   - The target tool **did not execute**.
   - Transient pre-execution faults are safe to retry within limits, budgets, and circuit breaker protection.
   - Permanent validation errors stop immediately without wasting attempts.
2. **Post-commit / lost-response faults** (`POST_COMMIT`): `lost_response`, `worker_crash`, `interrupted`.
   - Grounded in [coder/coder#27646](https://github.com/coder/coder/issues/27646) and [langchain-ai/langgraph#9106](https://github.com/langchain-ai/langgraph/issues/9106).
   - The target tool **already committed** its side effect durably, but the caller lost the response or crashed before recording completion.
   - Blind retries create duplicate side effects while returning apparent success.
3. **Post-execution payload corruption** (`POST_CORRUPTION`): `corrupted_payload` (dropped required field, truncated filename, invalid status, negative size).
   - Grounded in the [AWS Architecture Blog on Bedrock AgentCore resilience testing](https://aws.amazon.com/blogs/architecture/resilience-testing-your-agents-on-amazon-bedrock-agentcore/).
   - Caught by strict Pydantic receipt validation on tool return rather than trusting HTTP 200 status codes.
4. **Concurrency & restart scenarios**:
   - Simultaneous duplicate deliveries racing against the same idempotency key.
   - Fresh-connection and fresh-subprocess restarts after partial completion.
   - Partial resume of parallel approval branches (`approve-a` then `approve-b`) ensuring completed sibling `approve-a` never re-runs.
