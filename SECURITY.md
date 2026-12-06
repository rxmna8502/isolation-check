# Security Policy

## Supported Versions

Only the latest development alpha version and the `main` branch receive security updates:

| Version | Supported          |
| ------- | ------------------ |
| 0.3.0a3 | :white_check_mark: |
| < 0.3.0a3 | :x:              |

## Security Boundaries & Known Limitations

`isolation-check` creates and verifies supported isolation boundaries for local Git worktree environments (separate Compose projects, dedicated PostgreSQL volumes, and loopback `127.0.0.1` application ports). It does **not** provide complete host/container security isolation:
- All managed environments share the local Docker daemon and host kernel.
- Host bind mounts declared in Compose files remain shared on the host filesystem (`create` warns on bind mounts; `check` reports `UNKNOWN`).
- On Windows hosts, POSIX `0600` file permission bits are not enforced by the OS filesystem.

## Credential Storage & Secret Redaction

- Generated PostgreSQL passwords and `DATABASE_URL` values are written only to `.isolation-check/isolation.env` and `.isolation-check/compose.override.yaml` (created with `0600` mode on POSIX) and are excluded from `manifest.json`, `runtime-state.json`, and status reports.
- `redact_secrets()` scrubs `POSTGRES_PASSWORD` assignments (unquoted, single-quoted, and double-quoted including escaped quotes), PostgreSQL URIs (falling back to full-URL `[REDACTED]` if malformed or ambiguous), and explicit secret values from validation, verification, and lifecycle error output. Redaction is best-effort for supported patterns and does not guarantee that arbitrary or custom secret formats in third-party output can never leak.

## Reporting a Vulnerability

The `isolation-check` project takes security seriously. If you discover a security vulnerability—such as credential leakage, path traversal escapes, unsafe subprocess execution, or unintended access to host resources—please report it privately.

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, please report security vulnerabilities via:
- GitHub Private Vulnerability Reporting: [Report a vulnerability](https://github.com/rxmna8502/isolation-check/security/advisories/new)
- Or contact the maintainers directly via email: `sairamanladi2007@gmail.com` with the subject `[SECURITY] isolation-check vulnerability`.

### What to Include in Your Report
- A description of the vulnerability and its potential impact.
- Steps to reproduce or a minimal proof of concept.
- Affected components or CLI subcommands.

### Critical Safety Instructions
- **Do NOT post real secrets, production database URLs, access tokens, API keys, or private `.env` files** in vulnerability reports or issues.
- Always use sanitized values (e.g. `postgresql://user:[REDACTED]@host:5432/dbname`) in reproduction scripts.

### Response Timeline
- We will acknowledge receipt of your report within 48 hours.
- We will provide status updates as we investigate and develop a remediation.
- Once a fix is verified, a patch release and advisory will be coordinated.
