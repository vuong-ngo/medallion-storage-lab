"""Medallion ETL pipeline: Bronze (NDJSON) -> Silver + Quarantine -> Gold (Parquet + TSDB)."""

from __future__ import annotations

import calendar
import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from etl.config import (
    Settings,
    classify_tier,
    configure_duckdb_s3,
    get_pg_conn,
    get_s3_client,
    load_settings,
)

BRONZE_BUCKET = "lakehouse-bronze"
SILVER_BUCKET = "lakehouse-silver"
QUARANTINE_BUCKET = "lakehouse-quarantine"
GOLD_BUCKET = "lakehouse-gold"

CANONICAL_CATEGORIES = {
    "electronics": "Electronics",
    "home & kitchen": "Home & Kitchen",
    "apparel": "Apparel",
    "sports": "Sports",
    "beauty": "Beauty",
    "books": "Books",
}

CANONICAL_REGIONS = {
    "south": "South",
    "north": "North",
    "central": "Central",
    "mekong": "Mekong",
    "highlands": "Highlands",
}

DQ_DESCRIPTIONS = {
    "DQ-101": ("WARN", "Duplicate order_id routed to quarantine"),
    "DQ-201": ("ERROR", "Null or blank customer_id routed to quarantine"),
    "DQ-202": ("ERROR", "Null or blank category routed to quarantine"),
    "DQ-301": ("ERROR", "Non-positive quantity routed to quarantine"),
    "DQ-302": ("ERROR", "Non-positive unit_price routed to quarantine"),
    "DQ-401": ("ERROR", "Malformed order_timestamp routed to quarantine"),
    "DQ-501": ("INFO", "Inconsistent casing/whitespace auto-normalized into Silver"),
}

SILVER_SCHEMA = pa.schema(
    [
        ("order_id", pa.string()),
        ("customer_id", pa.string()),
        ("order_timestamp", pa.timestamp("us", tz="UTC")),
        ("order_date", pa.date32()),
        ("category", pa.string()),
        ("region", pa.string()),
        ("quantity", pa.int32()),
        ("unit_price", pa.float64()),
        ("gross_amount", pa.float64()),
        ("payment_method", pa.string()),
        ("ym", pa.string()),
    ]
)

QUARANTINE_SCHEMA = pa.schema(
    [
        ("order_id", pa.string()),
        ("batch_month", pa.string()),
        ("error_code", pa.string()),
        ("error_reason", pa.string()),
        ("raw_payload", pa.string()),
    ]
)


def _list_bronze_keys(s3: Any) -> list[str]:
    keys: list[str] = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=BRONZE_BUCKET, Prefix="raw_orders/"):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if key.endswith(".ndjson"):
                keys.append(key)
    keys.sort()
    return keys


def _table_to_parquet_bytes(table: pa.Table, compression: str = "snappy") -> bytes:
    buf = io.BytesIO()
    pq.write_table(table, buf, compression=compression)
    return buf.getvalue()


def _partition_age_days(ym: str, ref_date: date) -> int:
    year_str, month_str = ym.split("-", 1)
    year, month = int(year_str), int(month_str)
    last_day = calendar.monthrange(year, month)[1]
    end_of_month = date(year, month, last_day)
    effective_end = min(end_of_month, ref_date)
    return max(0, (ref_date - effective_end).days)


def _validate_record(
    rec: dict[str, Any],
    seen_order_ids: set[str],
) -> tuple[dict[str, Any] | None, str | None, bool]:
    ts_raw = rec.get("order_timestamp")
    try:
        parsed_dt = datetime.strptime(str(ts_raw), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None, "DQ-401", False

    customer_raw = rec.get("customer_id")
    if customer_raw is None or not str(customer_raw).strip():
        return None, "DQ-201", False

    cat_raw = rec.get("category")
    if cat_raw is None or not str(cat_raw).strip():
        return None, "DQ-202", False

    qty_raw = rec.get("quantity")
    try:
        qty = int(qty_raw) if qty_raw is not None else 0
    except (TypeError, ValueError):
        qty = 0
    if qty <= 0:
        return None, "DQ-301", False

    price_raw = rec.get("unit_price")
    try:
        price = float(price_raw) if price_raw is not None else 0.0
    except (TypeError, ValueError):
        price = 0.0
    if price <= 0.0:
        return None, "DQ-302", False

    order_id = str(rec.get("order_id", "")).strip()
    if not order_id or order_id in seen_order_ids:
        return None, "DQ-101", False
    seen_order_ids.add(order_id)

    cat_str = str(cat_raw)
    region_str = str(rec.get("region", ""))
    cat_norm = CANONICAL_CATEGORIES.get(cat_str.strip().lower(), cat_str.strip().title())
    region_norm = CANONICAL_REGIONS.get(region_str.strip().lower(), region_str.strip().title())
    was_normalized = (cat_str != cat_norm) or (region_str != region_norm)

    cleaned = {
        "order_id": order_id,
        "customer_id": str(customer_raw).strip(),
        "order_timestamp": parsed_dt,
        "order_date": parsed_dt.date(),
        "category": cat_norm,
        "region": region_norm,
        "quantity": qty,
        "unit_price": round(price, 2),
        "gross_amount": round(qty * price, 2),
        "payment_method": str(rec.get("payment_method", "unknown")).strip().lower(),
        "ym": parsed_dt.strftime("%Y-%m"),
    }
    return cleaned, None, was_normalized


def run_medallion_etl(settings: Settings) -> dict[str, Any]:
    started_at = datetime.now(UTC)
    s3 = get_s3_client(settings)

    bronze_keys = _list_bronze_keys(s3)
    if not bronze_keys:
        raise RuntimeError(f"No Bronze NDJSON files found in s3://{BRONZE_BUCKET}/raw_orders/")

    seen_order_ids: set[str] = set()
    silver_by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    quarantine_rows: list[dict[str, Any]] = []
    dq_counts: Counter[str] = Counter()
    rows_bronze = 0

    for key in bronze_keys:
        body = s3.get_object(Bucket=BRONZE_BUCKET, Key=key)["Body"].read().decode("utf-8")
        for line in body.splitlines():
            if not line.strip():
                continue
            rows_bronze += 1
            rec = json.loads(line)
            cleaned, err_code, was_normalized = _validate_record(rec, seen_order_ids)
            if err_code is not None:
                dq_counts[err_code] += 1
                quarantine_rows.append(
                    {
                        "order_id": str(rec.get("order_id", "")),
                        "batch_month": str(rec.get("batch_month", "")),
                        "error_code": err_code,
                        "error_reason": DQ_DESCRIPTIONS[err_code][1],
                        "raw_payload": line,
                    }
                )
            else:
                assert cleaned is not None
                if was_normalized:
                    dq_counts["DQ-501"] += 1
                silver_by_month[cleaned["ym"]].append(cleaned)

    rows_silver = sum(len(rows) for rows in silver_by_month.values())
    rows_quarantine = len(quarantine_rows)
    if rows_silver + rows_quarantine != rows_bronze:
        raise AssertionError(
            f"Reconciliation failed: silver({rows_silver}) + quarantine({rows_quarantine}) "
            f"!= bronze({rows_bronze})"
        )

    catalog_entries: list[dict[str, Any]] = []
    for ym in sorted(silver_by_month):
        part_rows = silver_by_month[ym]
        table = pa.Table.from_pylist(part_rows, schema=SILVER_SCHEMA)
        pq_bytes = _table_to_parquet_bytes(table, compression="snappy")
        sha256 = hashlib.sha256(pq_bytes).hexdigest()
        obj_key = f"clean_orders/ym={ym}/part-000.parquet"
        s3.put_object(
            Bucket=SILVER_BUCKET,
            Key=obj_key,
            Body=pq_bytes,
            ContentType="application/octet-stream",
        )
        catalog_entries.append(
            {
                "partition_month": ym,
                "medallion_layer": "silver",
                "storage_tier": "HOT",
                "disk_type": "ssd",
                "bucket_name": SILVER_BUCKET,
                "object_key": obj_key,
                "compression_codec": "snappy",
                "row_count": len(part_rows),
                "size_bytes": len(pq_bytes),
                "age_days": _partition_age_days(ym, settings.reference_date),
                "sha256_checksum": sha256,
            }
        )

    q_table = pa.Table.from_pylist(quarantine_rows, schema=QUARANTINE_SCHEMA)
    q_bytes = _table_to_parquet_bytes(q_table, compression="snappy")
    s3.put_object(
        Bucket=QUARANTINE_BUCKET,
        Key="rejected_orders/rejected_orders.parquet",
        Body=q_bytes,
        ContentType="application/octet-stream",
    )

    con = duckdb.connect(":memory:")
    configure_duckdb_s3(con, settings)
    silver_glob = f"s3://{SILVER_BUCKET}/clean_orders/ym=*/*.parquet"

    daily_rows = con.execute(
        f"""
        SELECT
            order_date,
            COUNT(*)::INTEGER AS total_orders,
            COUNT(DISTINCT customer_id)::INTEGER AS unique_customers,
            SUM(quantity)::INTEGER AS total_units,
            ROUND(SUM(gross_amount), 2) AS gross_revenue,
            ROUND(SUM(gross_amount) / COUNT(*), 2) AS avg_order_value
        FROM read_parquet('{silver_glob}')
        GROUP BY order_date
        ORDER BY order_date
        """
    ).fetchall()

    category_rows = con.execute(
        f"""
        WITH totals AS (
            SELECT SUM(gross_amount) AS all_rev FROM read_parquet('{silver_glob}')
        )
        SELECT
            category,
            COUNT(*)::INTEGER AS total_orders,
            SUM(quantity)::INTEGER AS total_units,
            ROUND(SUM(gross_amount), 2) AS gross_revenue,
            ROUND(100.0 * SUM(gross_amount) / (SELECT all_rev FROM totals), 2) AS revenue_share_pct,
            ROUND(SUM(gross_amount) / COUNT(*), 2) AS avg_order_value
        FROM read_parquet('{silver_glob}')
        GROUP BY category
        ORDER BY gross_revenue DESC
        """
    ).fetchall()

    regional_rows = con.execute(
        f"""
        WITH reg_cat AS (
            SELECT
                region,
                category,
                SUM(gross_amount) AS cat_rev,
                ROW_NUMBER() OVER (PARTITION BY region ORDER BY SUM(gross_amount) DESC) AS rn
            FROM read_parquet('{silver_glob}')
            GROUP BY region, category
        )
        SELECT
            s.region,
            COUNT(*)::INTEGER AS total_orders,
            COUNT(DISTINCT s.customer_id)::INTEGER AS unique_customers,
            ROUND(SUM(s.gross_amount), 2) AS gross_revenue,
            MAX(CASE WHEN rc.rn = 1 THEN rc.category END) AS top_category
        FROM read_parquet('{silver_glob}') s
        JOIN reg_cat rc ON s.region = rc.region AND rc.rn = 1
        GROUP BY s.region
        ORDER BY gross_revenue DESC
        """
    ).fetchall()

    overall_stats = con.execute(
        f"""
        SELECT
            COUNT(*)::BIGINT,
            COUNT(DISTINCT customer_id)::BIGINT,
            ROUND(SUM(gross_amount), 2),
            ROUND(SUM(gross_amount) / COUNT(*), 2)
        FROM read_parquet('{silver_glob}')
        """
    ).fetchone()
    assert overall_stats is not None
    con.close()

    daily_enriched: list[tuple[Any, ...]] = []
    for row in daily_rows:
        order_dt: date = row[0]
        age = max(0, (settings.reference_date - order_dt).days)
        tier = classify_tier(age, settings.hot_days, settings.warm_days)
        daily_enriched.append((*row, tier))

    gold_datasets = {
        "daily_revenue_kpi.parquet": pa.Table.from_pylist(
            [
                {
                    "order_date": r[0],
                    "total_orders": r[1],
                    "unique_customers": r[2],
                    "total_units": r[3],
                    "gross_revenue": float(r[4]),
                    "avg_order_value": float(r[5]),
                    "storage_tier": r[6],
                }
                for r in daily_enriched
            ]
        ),
        "category_revenue.parquet": pa.Table.from_pylist(
            [
                {
                    "category": r[0],
                    "total_orders": r[1],
                    "total_units": r[2],
                    "gross_revenue": float(r[3]),
                    "revenue_share_pct": float(r[4]),
                    "avg_order_value": float(r[5]),
                }
                for r in category_rows
            ]
        ),
        "regional_revenue.parquet": pa.Table.from_pylist(
            [
                {
                    "region": r[0],
                    "total_orders": r[1],
                    "unique_customers": r[2],
                    "gross_revenue": float(r[3]),
                    "top_category": r[4],
                }
                for r in regional_rows
            ]
        ),
    }

    for filename, table in gold_datasets.items():
        s3.put_object(
            Bucket=GOLD_BUCKET,
            Key=filename,
            Body=_table_to_parquet_bytes(table, compression="snappy"),
            ContentType="application/octet-stream",
        )

    rows_gold = len(daily_enriched) + len(category_rows) + len(regional_rows)
    finished_at = datetime.now(UTC)

    with get_pg_conn(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE gold_mart.daily_revenue_kpi;")
            cur.executemany(
                """
                INSERT INTO gold_mart.daily_revenue_kpi (
                    order_date, total_orders, unique_customers,
                    total_units, gross_revenue, avg_order_value, storage_tier
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                daily_enriched,
            )

            cur.execute("TRUNCATE TABLE gold_mart.category_revenue;")
            cur.executemany(
                """
                INSERT INTO gold_mart.category_revenue (
                    category, total_orders, total_units,
                    gross_revenue, revenue_share_pct, avg_order_value
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                category_rows,
            )

            cur.execute("TRUNCATE TABLE gold_mart.regional_revenue;")
            cur.executemany(
                """
                INSERT INTO gold_mart.regional_revenue (
                    region, total_orders, unique_customers, gross_revenue, top_category
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                regional_rows,
            )

            cur.executemany(
                """
                INSERT INTO metadata.storage_tier_catalog (
                    partition_month, medallion_layer, storage_tier, disk_type,
                    bucket_name, object_key, compression_codec, row_count,
                    size_bytes, age_days, sha256_checksum, migrated_at
                ) VALUES (
                    %(partition_month)s, %(medallion_layer)s, %(storage_tier)s, %(disk_type)s,
                    %(bucket_name)s, %(object_key)s, %(compression_codec)s, %(row_count)s,
                    %(size_bytes)s, %(age_days)s, %(sha256_checksum)s, NOW()
                )
                ON CONFLICT (partition_month, medallion_layer) DO UPDATE SET
                    storage_tier = EXCLUDED.storage_tier,
                    disk_type = EXCLUDED.disk_type,
                    bucket_name = EXCLUDED.bucket_name,
                    object_key = EXCLUDED.object_key,
                    compression_codec = EXCLUDED.compression_codec,
                    row_count = EXCLUDED.row_count,
                    size_bytes = EXCLUDED.size_bytes,
                    age_days = EXCLUDED.age_days,
                    sha256_checksum = EXCLUDED.sha256_checksum,
                    migrated_at = NOW()
                """,
                catalog_entries,
            )

            cur.execute(
                """
                INSERT INTO metadata.pipeline_runs (
                    pipeline_name, status, started_at, finished_at,
                    rows_bronze, rows_silver, rows_quarantine, rows_gold, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    "revenue_medallion_etl",
                    "SUCCESS",
                    started_at,
                    finished_at,
                    rows_bronze,
                    rows_silver,
                    rows_quarantine,
                    rows_gold,
                    f"Reconciled {rows_silver}+{rows_quarantine}={rows_bronze}; "
                    f"normalized DQ-501={dq_counts['DQ-501']}",
                ),
            )

            summary_rows = [
                ("total_bronze_rows", rows_bronze, None, "rows"),
                ("total_silver_rows", rows_silver, None, "rows"),
                ("total_quarantine_rows", rows_quarantine, None, "rows"),
                ("dq_normalized_rows", dq_counts["DQ-501"], None, "rows"),
                ("silver_partitions_count", len(catalog_entries), None, "partitions"),
                ("total_orders", overall_stats[0], None, "orders"),
                ("unique_customers", overall_stats[1], None, "customers"),
                ("total_gross_revenue", float(overall_stats[2]), None, "USD"),
                ("avg_order_value", float(overall_stats[3]), None, "USD"),
            ]
            cur.executemany(
                """
                INSERT INTO metadata.lab_summary (
                    metric_key, metric_value, metric_text, unit, updated_at
                ) VALUES (%s, %s, %s, %s, NOW())
                ON CONFLICT (metric_key) DO UPDATE SET
                    metric_value = EXCLUDED.metric_value,
                    metric_text = EXCLUDED.metric_text,
                    unit = EXCLUDED.unit,
                    updated_at = NOW()
                """,
                summary_rows,
            )

            event_ts = finished_at
            error_rows: list[tuple[Any, ...]] = []
            for code in sorted(DQ_DESCRIPTIONS):
                count = dq_counts.get(code, 0)
                if count > 0:
                    severity, msg = DQ_DESCRIPTIONS[code]
                    error_rows.append(
                        (
                            event_ts,
                            code,
                            severity,
                            "medallion_etl",
                            count,
                            code == "DQ-501",
                            f"{msg} ({count} rows)",
                        )
                    )
            error_rows.append(
                (
                    event_ts,
                    "CONT-000",
                    "INFO",
                    "etl-runner",
                    1,
                    True,
                    "Medallion ETL completed with exit code 0",
                )
            )
            cur.executemany(
                """
                INSERT INTO monitoring.error_events (
                    ts, error_code, severity, component, event_count, resolved, message
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                error_rows,
            )
        conn.commit()

    with get_pg_conn(settings, autocommit=True) as auto_conn, auto_conn.cursor() as cur:
        cur.execute(
            "CALL refresh_continuous_aggregate('gold_mart.monthly_revenue_cagg', NULL, NULL);"
        )

    metrics_snapshot = {
        "pipeline": "revenue_medallion_etl",
        "completed_at": finished_at.isoformat(),
        "rows_bronze": rows_bronze,
        "rows_silver": rows_silver,
        "rows_quarantine": rows_quarantine,
        "rows_gold": rows_gold,
        "silver_partitions": len(catalog_entries),
        "total_gross_revenue": float(overall_stats[2]),
        "avg_order_value": float(overall_stats[3]),
        "unique_customers": int(overall_stats[1]),
        "dq_counts": dict(sorted(dq_counts.items())),
    }
    settings.metrics_dir.mkdir(parents=True, exist_ok=True)
    (settings.metrics_dir / "medallion_metrics.json").write_text(
        json.dumps(metrics_snapshot, indent=2) + "\n",
        encoding="utf-8",
    )

    print(
        f"[etl] Reconciled Bronze({rows_bronze:,}) = Silver({rows_silver:,}) + "
        f"Quarantine({rows_quarantine:,}) | DQ-501 normalized={dq_counts['DQ-501']:,}"
    )
    print(
        f"[etl] Gold loaded: {len(daily_enriched)} daily KPIs, {len(category_rows)} categories, "
        f"{len(regional_rows)} regions | Total Gross Revenue = ${float(overall_stats[2]):,.2f}"
    )
    return metrics_snapshot


def run() -> dict[str, Any]:
    return run_medallion_etl(load_settings())


if __name__ == "__main__":
    run()
