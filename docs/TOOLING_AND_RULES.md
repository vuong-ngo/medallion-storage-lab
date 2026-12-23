# Tooling Standards & Project Rules

## 1. Approved Core Stack

| Layer | Tool | Image / Policy | License | Ports | Role |
| --- | --- | --- | --- | --- | --- |
| **Object Storage** | **SeaweedFS** | `chrislusf/seaweedfs:latest` | Apache 2.0 | `9333`, `8888`, `8333`, `8081-8083`, `9324-9327` | 3-tier S3 storage (`ssd` / `hdd` / `cold`), Filer UI, Master topology |
| **SQL & Time-Series** | **PostgreSQL 16 + TimescaleDB** | `timescale/timescaledb:latest-pg16` | Apache 2.0 / TSL | `5432` | Gold revenue marts, hypertables, compression, CAGG, metadata & monitoring |
| **ETL & Compute** | Python + DuckDB + PyArrow | `python:3.11-slim` (pinned deps) | MIT / Apache 2.0 | — | Revenue generation, Medallion ETL, SHA-256 tier migration, benchmarks |
| **Observability** | Prometheus + Exporter + Grafana | `prom/prometheus`, `grafana/grafana` | Apache 2.0 / AGPLv3 | `9090`, `9108`, `3000` | Metrics scraping, container health, error codes, revenue dashboards |
| **Orchestration** | Docker Compose | Compose v2+ | Apache 2.0 | — | Local on-premise deployment on bridge network `lakehouse-net` |

### Why SeaweedFS (Not MinIO)?

- Official public MinIO Community Docker repositories (`minio/minio`, `quay.io/minio/minio`) were discontinued and advanced Console admin tabs (Lifecycle/Tiers) were stripped from the AGPL UI to push commercial **AIStor**.
- **SeaweedFS** (Apache 2.0) is actively maintained, provides **O(1) disk seek** performance for small files (logs, chunks, assets), supports native disk-type routing (`fs.configure -disk=ssd|hdd|cold -rack=...`), exposes dedicated Prometheus `-metricsPort` flags, and ships multi-protocol access (S3, POSIX FUSE, WebDAV, Iceberg REST `:8181`, Lance `:9101`).

---

## 2. Named Volume Registry

| Volume | Mounted Service | Contents |
| --- | --- | --- |
| `sw-master-data` | `seaweed-master` | Raft topology state |
| `sw-vol-hot-data` | `seaweed-vol-hot` | Hot tier (`ssd`) volumes |
| `sw-vol-warm-data` | `seaweed-vol-warm` | Warm tier (`hdd`) volumes |
| `sw-vol-cold-data` | `seaweed-vol-cold` | Cold tier (`cold`) volumes |
| `sw-filer-data` | `seaweed-filer` | Filer namespace metadata |
| `timescaledb-data` | `lakehouse-timescaledb` | Hypertables, compressed chunks & catalog |
| `prometheus-data` | `lakehouse-prometheus` | Time-series metrics (7d retention) |
| `grafana-data` | `lakehouse-grafana` | Grafana state |
| `shared-metrics` | `etl-runner` | Exported `metrics.json` snapshot |

---

## 3. Core Project Rules

1. **Secret Hygiene**: Never commit `.env`, API keys, or passwords. Use placeholders in templates and keep lab credentials local only.
2. **Branching & Human Approval**: Follow [docs/BRANCHING.md](BRANCHING.md) (`main`, `develop`, `feat/*`, `infra/*`, `ci/*`, `docs/*`, `fix/*`, `chore/*`, `release/*`, `hotfix/*`, Conventional Commits). Never commit or push automatically without explicit review and confirmation.
3. **SeaweedFS & Alpine Guardrails**:
   - Use **`127.0.0.1`** (never `localhost`) in BusyBox/Alpine container healthchecks to avoid IPv6 `::1` failures.
   - Set explicit `-volumeGrowthCount` in `fs.configure` alongside `-max` on volume servers (default auto-growth is 7 volumes per bucket/collection).
   - Init containers (`seaweed-init`) must be idempotent and exit `0`.
4. **Zero-Data-Loss Tier Migration (4-Step Atomic Protocol)**:
   - (1) Read & re-encode Parquet (`ZSTD-3` Warm / `ZSTD-9` Cold) -> (2) Write target bucket -> (3) Read back and verify **SHA-256 checksum** -> (4) Update `metadata.storage_tier_catalog` **before** deleting the source Hot object.
5. **Mandatory Quarantine & Error Codes**: Never silently drop invalid revenue records. Route them to `lakehouse-quarantine` and log standardized codes to `monitoring.error_events`:
   - Data Quality: `DQ-101` (duplicate), `DQ-201`/`DQ-202` (null key/category), `DQ-301`/`DQ-302` (invalid qty/price), `DQ-401` (bad timestamp), `DQ-501` (auto-normalized string).
   - Storage & Lifecycle: `S3-404` (`NoSuchKey`), `S3-503` (throttling), `TIER-200` (verified move), `TIER-500` (checksum mismatch).
   - Database & Containers: `TSDB-200` (chunk compressed), `TSDB-500` (DB error), `CONT-000` (clean exit `0`), `CONT-ERR` (crash/restart/OOM).
6. **Atomic Exporter Metrics**: Collect Docker `stats()` into memory first and update Prometheus gauges in one pass — never call `.clear()` before slow I/O loops.

---

## 4. Editing & File Hygiene Rules

1. **Consistent Formatting & Quality Gates (`.editorconfig`, `pyproject.toml`, `Makefile`)**:
   - Use **UTF-8**, **LF** line endings, trailing newline, and trim trailing whitespace (`false` for `.md`).
   - Indentation: **4 spaces** for `*.py` (`max_line_length = 100`, enforced by Ruff in `pyproject.toml`) and `*.sql`; **2 spaces** for YAML, JSON, shell, and Markdown; **tabs** for `Makefile`.
   - Run `make check` locally before commits; `.github/workflows/ci.yml` enforces the same checks automatically on GitHub.
2. **Small, Focused Edits**:
   - Keep every change small, readable, and scoped to one clear purpose so diffs remain easy to review and learn from.
3. **Doc-Code Synchronization**:
   - Whenever a port, named volume, schema table, or error code changes, update `docs/ARCHITECTURE.md` and `docs/TOOLING_AND_RULES.md` in the same step.
4. **Naming & Folder Conventions**:
   - Place infrastructure configs under `infrastructure/`, pipeline code under `src/etl/`, helper commands under `scripts/`, and final evidence under `deliverables/`.
   - `snake_case` for Python modules and SQL objects (`src/etl/generate_revenue.py`, `daily_revenue_kpi`).
   - `kebab-case` for Docker services, buckets, racks, and Grafana dashboards (`seaweed-vol-hot`, `tier-warm`, `revenue-lakehouse`).
   - Numbered prefixes for step-by-step evidence screenshots (`deliverables/screenshots/01_docker_compose_up.png`, ...).
5. **Environment Separation**:
   - Never put real credentials inside `.env.example`; copy `.env.example` to `.env` locally (`.env` is git-ignored).

