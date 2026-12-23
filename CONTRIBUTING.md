# Contributing Guide

Thank you for contributing to **Medallion Storage Lab**. Keep changes small, reviewable, and well documented.

## Workflow

1. Branch from `develop` using the naming rules in [docs/BRANCHING.md](docs/BRANCHING.md) (`feat/*`, `infra/*`, `ci/*`, `fix/*`, `docs/*`, `chore/*`).
2. Follow formatting rules in [.editorconfig](.editorconfig) and [pyproject.toml](pyproject.toml).
3. Place files inside the approved layout (`infrastructure/`, `src/etl/`, `scripts/`, `docs/`, `deliverables/`).
4. Run checks locally before opening a PR:

```bash
make check
```

## Pull Requests

- Use Conventional Commits (e.g., `docs(repo): add ci workflow and templates`).
- Update [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/TOOLING_AND_RULES.md](docs/TOOLING_AND_RULES.md) whenever ports, volumes, schemas, or error codes change.
- Open PRs against `develop`; never force-push to `main` or `develop`.
- All commits and pushes require explicit human review.
