# Security Policy

## Scope

This repository is an **on-premise educational lab** using Docker Compose, SeaweedFS, and PostgreSQL (TimescaleDB). It is not hardened for direct public internet exposure.

## Secret Hygiene

- **Never commit** `.env`, `.env.local`, private keys (`*.pem`, `*.key`), API tokens, or real passwords.
- Copy [.env.example](.env.example) to `.env` for local runs (`.env` is git-ignored).
- Automated checks in `scripts/verify_repo.py` and `.github/workflows/ci.yml` reject tracked secret files.

## Container & Data Handling

- Bind local lab services to trusted localhost networks when testing on shared machines.
- Rotate default lab credentials before exposing any service beyond localhost.
- Never silently drop malformed data or logs; quarantine records and emit standardized error codes as defined in [docs/TOOLING_AND_RULES.md](docs/TOOLING_AND_RULES.md).

## Reporting Issues

If you spot an accidental secret or security misconfiguration in this repository, report it privately to `@vuong-ngo` before opening a public issue.
