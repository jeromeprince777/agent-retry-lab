---
name: update-docs
description: Keep Agent Retry Lab README, MkDocs documentation, and ADRs aligned with real verified code.
---

# Update Documentation

1. Update relevant files under `docs/`, `docs/adr/`, or `README.md` alongside code changes.
2. Keep benchmark numbers strictly tied to generated report artifacts — never fabricate metrics.
3. Preserve accurate badges and honest status for unreleased features.
4. Run `uv run mkdocs build --strict` to verify navigation, links, and formatting.
