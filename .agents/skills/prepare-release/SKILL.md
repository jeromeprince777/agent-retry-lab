---
name: prepare-release
description: Prepare a versioned release for Agent Retry Lab without unauthorized publishing.
---

# Prepare Release

1. Verify `main` is clean and all CI jobs pass.
2. Bump version in `pyproject.toml` and `src/agent_retry_lab/__init__.py`.
3. Update `CHANGELOG.md` from actual merged PRs and measured benchmarks.
4. Run `uv run python -m build` and `uv run twine check dist/*`.
5. Tag (`git tag -a vX.Y.Z -m "Release vX.Y.Z"`) and push tag to trigger draft GitHub Release.
6. Never trigger PyPI publishing (`publish_to_pypi=true`) without explicit maintainer authorization.
