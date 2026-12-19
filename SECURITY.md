# Security Policy

## Scope

Agent Retry Lab is a local/controlled reliability testing framework intended for **isolated environments and synthetic data only**. Do not run fault-injection experiments against production systems, real customer records, or live payment/messaging accounts.

## Supported Versions

| Version | Supported |
| :--- | :--- |
| `0.1.x` (pre-release development) | Best-effort fixes on `main` |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities in public GitHub issues.

Use GitHub Private Vulnerability Reporting on the repository's **Security** tab (`https://github.com/jeromeprince777/agent-retry-lab/security/advisories/new`). If private reporting is not available, open a minimal issue asking to establish a private contact channel without sharing exploit details.

Please include:
- A concise description of the issue and affected component/version.
- Steps to reproduce with synthetic data only.
- Impact assessment and suggested remediation, if known.

## Security Expectations for Contributors

- Never commit API keys, tokens, passwords, or `.env` files.
- Keep execution audit logs redacted — do not persist secrets or sensitive payloads.
- Grant minimum required permissions in GitHub Actions workflows (default to `contents: read`).
- Never run untrusted tool inputs directly via shell execution.
