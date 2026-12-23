# Project Scope & Control

## 1. Objectives

| # | Objective | Focus Area |
| --- | --- | --- |
| **1** | Study the **Medallion Architecture** in data design and compare it with the **Traditional Data Warehouse** | Revenue analytics domain (`Bronze` -> `Silver` + `Quarantine` -> `Gold` vs. Inmon/Kimball ETL) |
| **2** | Study **3-Tier Storage Tiering** (**Hot – Warm – Cold**) | Data age policies, disk hardware profiles (`ssd` / `hdd` / `cold`), compression codecs, latency vs. TCO trade-offs |
| **3** | Study and execute **On-Premise Deployment** | Local **Docker Compose** lab using **SeaweedFS** + **PostgreSQL (TimescaleDB)** + **Grafana** with step-by-step screenshots |

---

## 2. Revenue Dataset Scope

- **Domain**: E-commerce **revenue transactions** across **24 consecutive months** (deterministic seed for repeatability).
- **Volume Target**: ~60,000 raw order records in NDJSON format (~23 MB uncompressed) spanning all three storage tiers relative to a fixed reference date:
  - **HOT** (`<= 30 days`): active recent months.
  - **WARM** (`31 - 180 days`): mid-term reporting months.
  - **COLD** (`> 180 days`): historical audit/archive months.
- **Controlled Data-Quality Defects (~5%)**: duplicate order IDs, null `customer_id`/`category`, invalid `quantity`/`unit_price <= 0`, malformed timestamps, and inconsistent string casing/whitespace to validate the Silver cleaning and Quarantine gates.
- **Key Revenue KPIs (Gold Layer)**: daily gross revenue, average order value (AOV), unique customers, revenue by category, revenue by region, and monthly revenue rollups.

---

## 3. In-Scope Deliverables

| ID | Deliverable | Acceptance Criteria |
| --- | --- | --- |
| **D-01** | Research Report (`.docx` and/or `.pdf`) | Covers Objectives 1–3 with architecture diagrams, EDW vs. Medallion comparison, Hot–Warm–Cold TCO model, MinIO vs. SeaweedFS note, and measured lab results. |
| **D-02** | SeaweedFS 3-Tier Cluster | Master + 3 volume servers tagged with distinct racks/disk types (`hot-nvme`/`ssd`, `warm-hdd`/`hdd`, `cold-archive`/`cold`), Filer UI, S3 Gateway, and `fs.configure` routing. |
| **D-03** | PostgreSQL + TimescaleDB Serving Layer | `gold_mart` revenue tables (`daily_revenue_kpi` hypertable, `monthly_revenue_cagg` continuous aggregate, `category_revenue`, `regional_revenue`), `metadata` catalog, and `monitoring` tables. |
| **D-04** | Medallion Revenue Pipeline (DuckDB) | Ingests raw NDJSON into Bronze, writes clean Parquet (`ym=YYYY-MM`) to Silver, routes invalid rows to Quarantine with `DQ-*` error codes, and loads Gold revenue marts. |
| **D-05** | 3-Tier Lifecycle Manager & Benchmark | Re-encodes Warm (`ZSTD-3`) and Cold (`ZSTD-9`), archives cold Bronze (`gzip-9`), verifies SHA-256 before deleting source Hot copies, and benchmarks query latency per tier + federated SQL. |
| **D-06** | Monitoring & Screenshots | Grafana dashboards for revenue KPIs, 3-tier storage distribution, Docker container health/CPU/RAM/exit codes, and error codes, plus clean step-by-step screenshots. |

---

## 4. Out-of-Scope Boundaries

- Cloud-managed data platforms (AWS S3 Glacier, Azure Archive, BigQuery, Snowflake, Databricks SaaS).
- Deprecated or commercial MinIO offerings (community mirrors / AIStor licenses).
- Multi-region Kubernetes HA, physical LTO-9 tape libraries, and enterprise SSO/Vault/TLS PKI (documented conceptually as production extensions only).
- Distributed multi-node Spark / Trino clusters (DuckDB handles single-node lab compute).
