# Idempotency & External API Limitations

## What Idempotency Solves Here

- Retries of the same `(session_id, step_id, tool_name, tool_call_id)` derive the same `idempotency_key` and return the cached receipt once completed.
- Reusing the same `idempotency_key` with a different canonical JSON payload hash raises `PayloadConflictError` instead of silently mutating state.
- Two intentional calls with identical file bytes receive distinct `tool_call_id` values and execute independently.
- Competing concurrent callers synchronize on a unique `(scope, idempotency_key)` constraint so at most one claim proceeds.

## Honest Limitations of External APIs

No client-side library can create **exactly-once** execution against an arbitrary external system by itself. Specifically:

1. **No idempotency key support + no status lookup** (e.g., plain `POST /send-email` with no correlation ID search):
   - If a request commits remotely and times out before returning, the client genuinely cannot know whether the email was sent.
   - Agent Retry Lab models this in `attach_file_no_lookup_api`: safe recovery marks the operation `HUMAN_REVIEW_REQUIRED` instead of retrying blindly.
2. **Eventual consistency in status lookup endpoints**:
   - A `GET /status/{key}` call immediately after a timeout might temporarily return `404` while the remote write is still finalizing. Production integrations need bounded backoff and grace periods before declaring absence.
3. **Key retention TTLs**:
   - External APIs expire idempotency keys (commonly after 24 hours). Replaying an older workflow step outside that window bypasses server-side deduplication.
4. **Local ledger vs. remote side effect atomicity**:
   - There is no distributed two-phase commit across an AI harness database and third-party SaaS APIs; there is always a narrow crash window between external commit and local receipt persistence.
