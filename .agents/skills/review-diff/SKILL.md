---
name: review-diff
description: Review actual git diffs in Agent Retry Lab for correctness, transactions, races, redaction, and test gaps.
---

# Review Git Diff

1. Inspect `git status`, `git diff`, and `git diff --cached` directly — never review from memory.
2. Verify:
   - Transaction boundaries and unique constraints prevent duplicate writes under races.
   - No blind retry path exists for `POST_COMMIT` or `POST_CORRUPTION` unknown outcomes.
   - SQLite connections close cleanly (`contextlib.closing`) and ledger stays separate from oracle.
   - Audit logs redact credentials and omit private reasoning.
   - No hardcoded secrets, `.env`, local `*.db`, or fabricated results.
3. Confirm tests assert real oracle side-effect counts, not just workflow state.
4. Report concrete findings by severity with file/line references and recommended fixes.
