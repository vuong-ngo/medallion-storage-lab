# Medallion Storage Lab

**On-Premise Revenue Lakehouse & 3-Tier Storage (Hot / Warm / Cold)** built with **SeaweedFS**, **PostgreSQL (TimescaleDB)**, **DuckDB**, **Prometheus**, **Grafana**, and **Docker Compose**.

---

## Project Goals

1. **Medallion Data Architecture**: Design and study the Medallion pattern (`Bronze` -> `Silver` + `Quarantine` -> `Gold`) on a **revenue dataset**, and compare it against a traditional **Data Warehouse** (Inmon / Kimball).
2. **3-Tier Storage Tiering (Hot / Warm / Cold)**: Partition and migrate revenue data across three physical disk tiers (`ssd` / `hdd` / `cold`) with tiered compression (`Snappy` / `ZSTD-3` / `ZSTD-9`), SHA-256 integrity checks, and TCO analysis.
3. **On-Premise Deployment**: Deploy the full stack locally with **Docker Compose** using **SeaweedFS** and **PostgreSQL (TimescaleDB)**, observed through **Grafana** (revenue analytics + container health & error-code tracking).

### Final Submission Outputs

- **Research Report**: `.docx` and/or `.pdf` covering Goals 1, 2, and 3.
- **On-Premise Docker Implementation**: Reproducible stack + **step-by-step screenshots** of deployment, data tiers, database queries, and monitoring dashboards.

---

## Project Control Documents

| File | Purpose |
| --- | --- |
| [docs/SCOPE.md](docs/SCOPE.md) | Objectives, revenue dataset scope, deliverables, and out-of-scope boundaries |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Medallion revenue flow, Hot/Warm/Cold tiering map, Docker topology, and PostgreSQL/TimescaleDB schemas |
| [docs/TOOLING_AND_RULES.md](docs/TOOLING_AND_RULES.md) | Approved stack (SeaweedFS + PostgreSQL/TimescaleDB), port/volume registry, error codes, and editing rules |
| [docs/BRANCHING.md](docs/BRANCHING.md) | Git Flow model (`main`, `develop`, `release/*`, `hotfix/*`, `feat/*`, `infra/*`, `ci/*`, `docs/*`, `fix/*`, `chore/*`), ownership map, Conventional Commits, and CI/CD triggers |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contributor workflow, PR checklist, and local verification command |
| [SECURITY.md](SECURITY.md) | Secret hygiene, lab network boundaries, and issue reporting policy |

---

## Repository Structure (5 Core Folders)

```text
medallion-storage-lab/
├── .github/                        # CI/CD workflows, PR/issue templates & CODEOWNERS
│   ├── workflows/
│   │   ├── ci.yml                  # Repo hygiene, compose/shellcheck & Ruff checks
│   │   └── release.yml             # Tag-based GitHub Release automation (v*.*.*)
│   ├── ISSUE_TEMPLATE/             # Task & bug report templates
│   ├── CODEOWNERS
│   └── PULL_REQUEST_TEMPLATE.md
├── docs/                           # Control docs, architecture, scope, rules & branching
│   ├── ARCHITECTURE.md
│   ├── BRANCHING.md
│   ├── SCOPE.md
│   └── TOOLING_AND_RULES.md
├── infrastructure/                 # Declarative infrastructure & observability configs
│   ├── seaweedfs/                  # compose.seaweedfs.yml, S3 IAM template & init scripts
│   ├── postgres/                   # compose.timescaledb.yml, schema & hypertable init SQL
│   └── observability/              # compose.observability.yml (Prometheus, exporter, Grafana)
│       ├── exporter/               # Docker container & error-code exporter
│       ├── prometheus/             # Prometheus scrape configuration
│       └── grafana/
│           ├── provisioning/       # Auto-provisioned datasources & provider
│           └── dashboards/         # Dashboard JSON definitions
├── src/                            # Application & data pipeline source code
│   └── etl/                        # compose.etl.yml, revenue generator & tiering manager
├── scripts/                        # Reusable helper commands (verify, capture, cleanup)
│   └── verify_repo.py              # Stdlib-only verifier (secrets, links, JSON/YAML)
├── deliverables/                   # Final submission evidence & reports
│   ├── report/                     # .docx / .pdf research report
│   └── screenshots/                # Numbered step-by-step screenshots (01_*.png, ...)
├── .editorconfig                   # Cross-editor formatting rules
├── .env.example                    # Safe environment variable template
├── .gitignore
├── .pre-commit-config.yaml         # Local pre-commit hooks (hygiene + Ruff)
├── CONTRIBUTING.md
├── docker-compose.yml              # Root Compose orchestrator (includes module stacks)
├── LICENSE
├── Makefile                        # Developer task runner (help, check, status)
├── pyproject.toml                  # Python metadata, Ruff & pytest configuration
├── README.md
└── SECURITY.md
```

---

## Quick Check

Run repository hygiene checks locally (tracked secret guard, relative Markdown links, JSON/YAML validation):

```bash
make check
```

---

## License

MIT License — Copyright (c) 2026 Vuong Ngo. See [LICENSE](LICENSE).
