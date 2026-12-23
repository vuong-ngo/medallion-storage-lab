-- Initialize PostgreSQL 16 + TimescaleDB schemas for Medallion Storage Lab.
-- Idempotent: safe to inspect and re-run without destructive side effects.

CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE SCHEMA IF NOT EXISTS gold_mart;
CREATE SCHEMA IF NOT EXISTS metadata;
CREATE SCHEMA IF NOT EXISTS monitoring;

-- =============================================================================
-- 1. Gold Mart Schema (Revenue Serving Layer)
-- =============================================================================

CREATE TABLE IF NOT EXISTS gold_mart.daily_revenue_kpi (
    order_date        DATE PRIMARY KEY,
    total_orders      INTEGER NOT NULL DEFAULT 0,
    unique_customers  INTEGER NOT NULL DEFAULT 0,
    total_units       INTEGER NOT NULL DEFAULT 0,
    gross_revenue     NUMERIC(14, 2) NOT NULL DEFAULT 0,
    avg_order_value   NUMERIC(12, 2) NOT NULL DEFAULT 0,
    storage_tier      VARCHAR(16) NOT NULL DEFAULT 'hot',
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

SELECT create_hypertable(
    'gold_mart.daily_revenue_kpi',
    'order_date',
    chunk_time_interval => INTERVAL '90 days',
    if_not_exists => TRUE
);

ALTER TABLE gold_mart.daily_revenue_kpi SET (
    timescaledb.compress,
    timescaledb.compress_orderby = 'order_date DESC'
);

SELECT add_compression_policy(
    'gold_mart.daily_revenue_kpi',
    INTERVAL '90 days',
    if_not_exists => TRUE
);

CREATE MATERIALIZED VIEW IF NOT EXISTS gold_mart.monthly_revenue_cagg
WITH (timescaledb.continuous) AS
SELECT
    time_bucket(INTERVAL '30 days', order_date) AS bucket_month,
    SUM(total_orders)::BIGINT AS total_orders,
    SUM(unique_customers)::BIGINT AS customer_order_days,
    SUM(total_units)::BIGINT AS total_units,
    SUM(gross_revenue)::NUMERIC(14, 2) AS gross_revenue,
    CASE
        WHEN SUM(total_orders) > 0
            THEN ROUND(SUM(gross_revenue) / SUM(total_orders), 2)
        ELSE 0::NUMERIC(12, 2)
    END AS avg_order_value
FROM gold_mart.daily_revenue_kpi
GROUP BY time_bucket(INTERVAL '30 days', order_date)
WITH NO DATA;

SELECT add_continuous_aggregate_policy(
    'gold_mart.monthly_revenue_cagg',
    start_offset => INTERVAL '730 days',
    end_offset => INTERVAL '1 day',
    schedule_interval => INTERVAL '1 hour',
    if_not_exists => TRUE
);

CREATE TABLE IF NOT EXISTS gold_mart.category_revenue (
    category           VARCHAR(100) PRIMARY KEY,
    total_orders       INTEGER NOT NULL DEFAULT 0,
    total_units        INTEGER NOT NULL DEFAULT 0,
    gross_revenue      NUMERIC(14, 2) NOT NULL DEFAULT 0,
    revenue_share_pct  NUMERIC(6, 2) NOT NULL DEFAULT 0,
    avg_order_value    NUMERIC(12, 2) NOT NULL DEFAULT 0,
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS gold_mart.regional_revenue (
    region            VARCHAR(64) PRIMARY KEY,
    total_orders      INTEGER NOT NULL DEFAULT 0,
    unique_customers  INTEGER NOT NULL DEFAULT 0,
    gross_revenue     NUMERIC(14, 2) NOT NULL DEFAULT 0,
    top_category      VARCHAR(100),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- =============================================================================
-- 2. Metadata Schema (Pipeline Audit, Tier Catalog & Benchmarks)
-- =============================================================================

CREATE TABLE IF NOT EXISTS metadata.pipeline_runs (
    run_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline_name    VARCHAR(100) NOT NULL,
    status           VARCHAR(32) NOT NULL,
    started_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at      TIMESTAMPTZ,
    rows_bronze      BIGINT NOT NULL DEFAULT 0,
    rows_silver      BIGINT NOT NULL DEFAULT 0,
    rows_quarantine  BIGINT NOT NULL DEFAULT 0,
    rows_gold        BIGINT NOT NULL DEFAULT 0,
    notes            TEXT
);

CREATE TABLE IF NOT EXISTS metadata.storage_tier_catalog (
    partition_month    VARCHAR(16) NOT NULL,
    medallion_layer    VARCHAR(32) NOT NULL,
    storage_tier       VARCHAR(16) NOT NULL,
    disk_type          VARCHAR(16) NOT NULL,
    bucket_name        VARCHAR(64) NOT NULL,
    object_key         TEXT NOT NULL,
    compression_codec  VARCHAR(32) NOT NULL,
    row_count          BIGINT NOT NULL DEFAULT 0,
    size_bytes         BIGINT NOT NULL DEFAULT 0,
    age_days           INTEGER NOT NULL DEFAULT 0,
    sha256_checksum    CHAR(64) NOT NULL,
    migrated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (partition_month, medallion_layer)
);

CREATE TABLE IF NOT EXISTS metadata.tier_benchmark (
    id                      BIGSERIAL PRIMARY KEY,
    benchmarked_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    query_name              VARCHAR(100) NOT NULL,
    storage_tier            VARCHAR(16) NOT NULL,
    latency_ms              NUMERIC(10, 2) NOT NULL,
    rows_scanned            BIGINT NOT NULL DEFAULT 0,
    bytes_stored            BIGINT NOT NULL DEFAULT 0,
    monthly_tco_usd_per_tb  NUMERIC(10, 2) NOT NULL DEFAULT 0,
    notes                   TEXT
);

CREATE TABLE IF NOT EXISTS metadata.lab_summary (
    metric_key    VARCHAR(100) PRIMARY KEY,
    metric_value  NUMERIC(18, 4),
    metric_text   TEXT,
    unit          VARCHAR(32),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- =============================================================================
-- 3. Monitoring Schema (Container Health & Standardized Error Codes)
-- =============================================================================

CREATE TABLE IF NOT EXISTS monitoring.container_metrics (
    ts              TIMESTAMPTZ NOT NULL,
    container_name  VARCHAR(100) NOT NULL,
    service_group   VARCHAR(32) NOT NULL,
    status          VARCHAR(32) NOT NULL,
    health          VARCHAR(32) NOT NULL,
    cpu_percent     NUMERIC(6, 2) NOT NULL DEFAULT 0,
    memory_mb       NUMERIC(10, 2) NOT NULL DEFAULT 0,
    restart_count   INTEGER NOT NULL DEFAULT 0,
    exit_code       INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (ts, container_name)
);

SELECT create_hypertable(
    'monitoring.container_metrics',
    'ts',
    chunk_time_interval => INTERVAL '1 day',
    if_not_exists => TRUE
);

CREATE INDEX IF NOT EXISTS idx_container_metrics_name_ts
    ON monitoring.container_metrics (container_name, ts DESC);

CREATE TABLE IF NOT EXISTS monitoring.error_events (
    ts           TIMESTAMPTZ NOT NULL,
    id           BIGSERIAL NOT NULL,
    error_code   VARCHAR(32) NOT NULL,
    severity     VARCHAR(16) NOT NULL,
    component    VARCHAR(64) NOT NULL,
    event_count  INTEGER NOT NULL DEFAULT 1,
    resolved     BOOLEAN NOT NULL DEFAULT FALSE,
    message      TEXT NOT NULL,
    PRIMARY KEY (ts, id)
);

SELECT create_hypertable(
    'monitoring.error_events',
    'ts',
    chunk_time_interval => INTERVAL '7 days',
    if_not_exists => TRUE
);

CREATE INDEX IF NOT EXISTS idx_error_events_code_ts
    ON monitoring.error_events (error_code, ts DESC);
