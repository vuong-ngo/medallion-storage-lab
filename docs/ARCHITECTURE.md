# System Architecture

This document maps the **Revenue Medallion Lakehouse**, **3-Tier Storage (Hot / Warm / Cold)**, **On-Premise Docker Topology**, and **PostgreSQL / TimescaleDB schemas**.

---

## 1. Medallion Revenue Pipeline

```mermaid
flowchart LR
  SRC["E-Commerce Sources<br/>(24 Months Revenue Data)"] --> BR["Bronze Layer<br/>(Raw NDJSON on SeaweedFS ssd)"]
  BR --> ETL["DuckDB ETL<br/>(httpfs + PyArrow)"]
  ETL --> SV["Silver Layer<br/>(Clean Parquet ym=YYYY-MM)"]
  ETL -.-> QT["Quarantine<br/>(Rejected Revenue Rows)"]
  ETL -.-> ERR["monitoring.error_events<br/>(DQ-101..DQ-501)"]
  SV --> GD["Gold Layer<br/>(Revenue KPIs: Parquet + TimescaleDB)"]
  GD --> BI["Grafana Revenue &<br/>Monitoring Dashboards"]
```

| Layer | Purpose | Format & Mutability | Storage Location |
| --- | --- | --- | --- |
| **Bronze** | Immutable raw revenue records for audit and replay | NDJSON, append-only | SeaweedFS `lakehouse-bronze` (`ssd`); >180d archived `gzip-9` to `tier-cold` |
| **Silver** | Deduplicated, validated, standardized revenue rows | Parquet (`ym=YYYY-MM`) | Routed across Hot (`ssd`), Warm (`hdd`), Cold (`cold`) |
| **Quarantine** | Rejected rows isolated with reason codes (zero silent drops) | Parquet | SeaweedFS `lakehouse-quarantine` (`ssd`) |
| **Gold** | Revenue KPIs optimized for fast BI queries | Parquet + TimescaleDB | SeaweedFS `lakehouse-gold` (`ssd`) + PostgreSQL/TimescaleDB `gold_mart` |

---

## 2. 3-Tier Storage Tiering (Hot / Warm / Cold)

```mermaid
flowchart LR
  HOT["HOT Tier (&lt;= 30d)<br/>rack: hot-nvme | disk: ssd<br/>Parquet + Snappy<br/>~$80 / TB / mo"]
  WARM["WARM Tier (31-180d)<br/>rack: warm-hdd | disk: hdd<br/>Parquet + ZSTD-3<br/>~$22 / TB / mo"]
  COLD["COLD Tier (&gt; 180d)<br/>rack: cold-archive | disk: cold<br/>Parquet + ZSTD-9 / gzip-9<br/>~$6 / TB / mo"]

  HOT -->|"age &gt; 30d + SHA-256"| WARM
  WARM -->|"age &gt; 180d + SHA-256"| COLD
```

| Tier | Age Policy | SeaweedFS Bucket / Prefix | Rack / Disk | Compression | Query Profile |
| --- | --- | --- | --- | --- | --- |
| **HOT** | `<= 30 days` | `lakehouse-silver/clean_orders/` | `hot-nvme` / `ssd` | `Snappy` | Frequent dashboards & real-time analytics (`< 10 ms` target) |
| **WARM** | `31 - 180 days` | `tier-warm/silver/` | `warm-hdd` / `hdd` | `ZSTD-3` | Periodic weekly/monthly revenue reconciliation |
| **COLD** | `> 180 days` | `tier-cold/silver/`, `tier-cold/bronze_archive/` | `cold-archive` / `cold` | `ZSTD-9` / `gzip-9` | Compliance audit, long-term replay, rare reads |

---

## 3. On-Premise Docker Topology

```mermaid
flowchart TB
  subgraph NET["Docker Network: lakehouse-net"]
    direction LR
    subgraph SW["SeaweedFS 3-Tier Storage"]
      M["seaweed-master<br/>:9333 | metrics :9324"]
      F["seaweed-filer<br/>:8888 | metrics :9326"]
      S3["seaweed-s3<br/>:8333 | metrics :9327"]
      VH["seaweed-vol-hot<br/>ssd :8081"]
      VW["seaweed-vol-warm<br/>hdd :8082"]
      VC["seaweed-vol-cold<br/>cold :8083"]
      INIT["seaweed-init<br/>(fs.configure, exit 0)"]
    end

    subgraph DATA["Compute & PostgreSQL / TimescaleDB"]
      ETL["etl-runner<br/>Python + DuckDB + PyArrow"]
      TSDB["lakehouse-timescaledb<br/>PG 16 + TimescaleDB :5432"]
    end

    subgraph OBS["Observability"]
      EXP["container-exporter<br/>docker.sock :9108"]
      PROM["lakehouse-prometheus<br/>:9090 (5s scrape)"]
      GRAF["lakehouse-grafana<br/>:3000 (2 Dashboards)"]
    end
  end

  INIT --> M
  M --> VH & VW & VC
  S3 --> F --> M
  ETL --> S3
  ETL --> TSDB
  EXP --> TSDB
  EXP -.-> PROM
  VH & VW & VC -.-> PROM
  PROM --> GRAF
  TSDB --> GRAF
```

---

## 4. PostgreSQL / TimescaleDB Schema Contract

| Schema.Object | Type | Key / Chunk Interval | Purpose |
| --- | --- | --- | --- |
| `gold_mart.daily_revenue_kpi` | Hypertable (compressed > 90d) | `order_date` (`90 days`) | Daily orders, customers, gross revenue, AOV, tier tag |
| `gold_mart.monthly_revenue_cagg` | Continuous Aggregate | `time_bucket('30 days', order_date)` | Pre-aggregated monthly revenue for BI |
| `gold_mart.category_revenue` | Table | `category` | Revenue, units, and share % by product category |
| `gold_mart.regional_revenue` | Table | `region` | Orders, revenue, and top category by region |
| `metadata.pipeline_runs` | Table | `run_id` | ETL execution audit and row counts |
| `metadata.storage_tier_catalog` | Table | `(partition_month, medallion_layer)` | Tier, `disk_type`, bucket, codec, size, age, SHA-256 |
| `metadata.tier_benchmark` | Table | `id` | Measured latency and TCO unit cost per tier |
| `metadata.lab_summary` | Table | `metric_key` | Summary KPI values powering Grafana stat cards |
| `monitoring.container_metrics` | Hypertable | `ts` (`1 day`) | Docker status, health, CPU%, RAM MB, restarts, exit code |
| `monitoring.error_events` | Hypertable | `ts` (`7 days`) | Error codes, severity, counts, and resolution status |
