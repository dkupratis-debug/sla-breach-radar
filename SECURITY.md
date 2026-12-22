# Security Policy

## Supported versions

Security fixes are applied to the latest `main` branch of this repository.

## Reporting a vulnerability

Please report suspected vulnerabilities privately. Do **not** open a public GitHub issue for security reports.

Email: [kupratis@gmail.com](mailto:kupratis@gmail.com)

Include:

- A short description of the issue and its impact
- Steps to reproduce
- Affected version or commit, if known
- Any suggested remediation

You should receive an acknowledgement within 7 days. Please give a reasonable window to investigate and ship a fix before any public disclosure.

## Scope notes

This project is a portfolio SLA tracker. Demo webhook ingestion can run without `SLA_WEBHOOK_SECRET` for local use. Production-style deployments should set `SLA_WEBHOOK_SECRET` so `X-SLA-Signature` HMAC-SHA256 verification is enforced.
