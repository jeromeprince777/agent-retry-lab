# GitHub Actions Integration

Use the bundled composite action `.github/actions/reliability-gate` to test AI agent reliability inside pull requests using minimum `contents: read` permissions:

```yaml
permissions:
  contents: read

jobs:
  reliability-gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: ./.github/actions/reliability-gate
        with:
          seed: "42"
          baseline: "examples/baseline_report.json"
          max-duplicate-rate: "0.0"
          min-recovery-rate: "1.0"
          max-missing-rate: "0.0"
          max-false-success-rate: "0.0"
```

The action writes a Markdown comparison table to `$GITHUB_STEP_SUMMARY`, checks regressions against the committed baseline JSON, and fails the job whenever thresholds are exceeded.
