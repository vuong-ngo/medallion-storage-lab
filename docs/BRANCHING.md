# Branching Strategy & Git Workflow

This repository follows a structured **Git Flow** branching model with explicit branch ownership, merge strategies, release gates, and automated CI checks.

---

## 1. Branch Architecture

```mermaid
flowchart LR
  subgraph WORK["Short-Lived Topic Branches"]
    CHORE["chore/*"]
    CI["ci/*"]
    DOCS["docs/*"]
    INFRA["infra/*"]
    FEAT["feat/*"]
    FIX["fix/*"]
  end

  DEV["develop<br/>(integration branch)"]
  REL["release/vX.Y.Z<br/>(release stabilization)"]
  MAIN["main<br/>(protected releases & tags)"]
  HOTFIX["hotfix/*<br/>(urgent production fixes)"]

  CHORE & CI & DOCS & INFRA & FEAT & FIX --> DEV
  DEV --> REL
  REL -->|"--no-ff + tag vX.Y.Z"| MAIN
  REL -.->|"back-merge"| DEV
  MAIN --> HOTFIX
  HOTFIX -->|"--no-ff + patch tag"| MAIN
  HOTFIX -.->|"back-merge"| DEV
```

---

## 2. Branch Allocation & Merge Policy

| Branch Pattern | Base Branch | Merge Target | Merge Strategy | Lifetime | Purpose |
| --- | --- | --- | --- | --- | --- |
| `main` | — | — | `--no-ff` only (from `release/*`, `hotfix/*`) | Permanent | Protected, verified releases tagged `vX.Y.Z` |
| `develop` | `main` | `release/vX.Y.Z` | `--no-ff` or squash PR | Permanent | Protected integration branch for reviewed changes |
| `chore/<scope>` | `develop` | `develop` | `--no-ff` (or squash PR) | Short-lived | Scaffolding, folder layout, `.env.example`, maintenance |
| `ci/<scope>` | `develop` | `develop` | `--no-ff` (or squash PR) | Short-lived | `.github/workflows/*`, templates, `Makefile`, `pyproject.toml`, pre-commit, verifier |
| `docs/<scope>` | `develop` | `develop` | `--no-ff` (or squash PR) | Short-lived | `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/*.md`, reports |
| `infra/<scope>` | `develop` | `develop` | `--no-ff` (or squash PR) | Short-lived | `infrastructure/` (Docker Compose, SeaweedFS, TimescaleDB, observability) |
| `feat/<scope>` | `develop` | `develop` | `--no-ff` (or squash PR) | Short-lived | Application/pipeline features under `src/etl/` |
| `fix/<scope>` | `develop` | `develop` | `--no-ff` (or squash PR) | Short-lived | Non-urgent bug fixes targeting `develop` |
| `release/vX.Y.Z` | `develop` | `main` + `develop` | `--no-ff` + annotated tag | Short-lived | Final verification, changelog/version freeze before promoting to `main` |
| `hotfix/<issue>` | `main` | `main` + `develop` | `--no-ff` + patch tag | Short-lived | Urgent fixes applied directly on top of `main`, then back-merged |

---

## 3. Repository Folder-to-Branch Ownership Map

| Repository Path | Recommended Branch | Example Scope |
| --- | --- | --- |
| `.env.example`, `**/.gitkeep` | `chore/repo-skeleton` | Initial directory layout & safe env template |
| `.github/`, `.pre-commit-config.yaml`, `Makefile`, `pyproject.toml`, `scripts/verify_repo.py` | `ci/workflows-and-quality` | CI/CD pipelines, templates, linter & verifier |
| `README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `docs/*.md` | `docs/project-governance` | Architecture, scope, rules & branching specs |
| `infrastructure/seaweedfs/` | `infra/seaweedfs-cluster` | SeaweedFS 3-tier volumes, IAM & routing scripts |
| `infrastructure/postgres/` | `infra/timescaledb-schema` | PostgreSQL/TimescaleDB hypertables & init SQL |
| `infrastructure/observability/` | `infra/observability-stack` | Prometheus, container exporter & Grafana dashboards |
| `src/etl/` (Medallion pipeline) | `feat/revenue-medallion-etl` | Revenue generator, Bronze/Silver/Quarantine/Gold ETL |
| `src/etl/` (Tier lifecycle) | `feat/storage-tiering` | Hot/Warm/Cold migration, SHA-256 checks & benchmarks |
| `deliverables/report/`, `deliverables/screenshots/` | `docs/research-report` | Final report (`.docx`/`.pdf`) and evidence screenshots |

---

## 4. Conventional Commits Standard

Format: `<type>(<scope>): <concise imperative summary>` (lowercase)

| Type | Scope Examples | Example Commit Message |
| --- | --- | --- |
| `feat` | `etl`, `tiering`, `benchmark` | `feat(etl): route invalid revenue records to quarantine` |
| `fix` | `seaweedfs`, `exporter`, `grafana` | `fix(seaweedfs): use 127.0.0.1 in busybox healthcheck probes` |
| `infra` | `docker`, `seaweedfs`, `postgres`, `grafana` | `infra(seaweedfs): configure ssd, hdd, and cold volume racks` |
| `ci` | `workflows`, `templates`, `quality` | `ci(workflows): add hygiene checks and release automation` |
| `docs` | `repo`, `arch`, `scope`, `branching` | `docs(branching): define branch allocation and release flow` |
| `chore` | `repo`, `skeleton`, `config` | `chore(repo): initialize folder skeleton and env template` |
| `refactor` | `etl`, `exporter` | `refactor(etl): extract shared s3 client helper` |
| `test` | `etl`, `tiering`, `verifier` | `test(verifier): cover broken relative markdown link check` |

---

## 5. Branch Protection & Release Tagging

### Recommended GitHub Branch Protection (`main` & `develop`)

- Require a Pull Request before merging (no direct pushes to `main`).
- Require status checks to pass: `Repository Hygiene` and `Python Lint & Format`.
- Require branches to be up to date before merging.
- Disallow force-pushes and branch deletions.
- Delete short-lived topic branches automatically after merge.

### Semantic Versioning Tags (`vX.Y.Z`)

| Tag | Description |
| --- | --- |
| `v0.1.0` | Initial folder skeleton, CI/CD workflows, quality tooling, and governance docs |
| `v0.2.0` | Running SeaweedFS 3-tier + PostgreSQL/TimescaleDB infrastructure stack |
| `v1.0.0` | Complete lab with Medallion pipeline, tiering benchmarks, observability, and report |

---

## 6. CI/CD Automation Triggers

| Workflow | Trigger | Checks / Action |
| --- | --- | --- |
| `.github/workflows/ci.yml` | Push to `main`, `develop`, `feat/**`, `infra/**`, `ci/**`, `fix/**`, `docs/**`, `chore/**`, `release/**`, `hotfix/**`; PRs to `main`, `develop`, `release/**` | Runs `scripts/verify_repo.py`, PyYAML validation, conditional `docker compose config --quiet`, conditional `shellcheck`, and conditional `ruff check` / `ruff format --check` |
| `.github/workflows/release.yml` | Push tag matching `v*.*.*` | Re-runs `scripts/verify_repo.py` and creates a GitHub Release with generated notes |

---

## 7. Command Cheatsheet

```bash
# 1. Start a topic branch from develop
git checkout develop
git checkout -b chore/repo-skeleton

# 2. Review and commit atomically
git status
git add <files>
git commit -m "chore(repo): initialize folder skeleton and env template"

# 3. Merge topic branch back into develop (delete branch after merge)
git checkout develop
git merge --no-ff chore/repo-skeleton
git branch -d chore/repo-skeleton

# 4. Prepare a release branch from develop
git checkout -b release/v0.1.0 develop
make check

# 5. Promote release to main, tag it, and back-merge to develop
git checkout main
git merge --no-ff release/v0.1.0
git tag -a v0.1.0 -m "v0.1.0: repository skeleton, CI/CD workflows, and governance docs"
git checkout develop
git merge --no-ff release/v0.1.0
git branch -d release/v0.1.0

# 6. Push branches and release tag (only after human review)
git push -u origin develop
git push origin main v0.1.0
```

> **Rule**: Never force-push to `main` or `develop`, and always obtain explicit human review before pushing to `origin`.
