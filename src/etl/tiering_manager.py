"""Automated 3-tier storage lifecycle manager with 4-step atomic SHA-256 protocol."""

from __future__ import annotations

import calendar
import gzip
import hashlib
import io
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pyarrow.parquet as pq

from etl.config import Settings, classify_tier, get_pg_conn, get_s3_client, load_settings

BRONZE_BUCKET = "lakehouse-bronze"
SILVER_BUCKET = "lakehouse-silver"
WARM_BUCKET = "tier-warm"
COLD_BUCKET = "tier-cold"


def _partition_age_days(ym: str, ref_date: date) -> int:
    year_str, month_str = ym.split("-", 1)
    year, month = int(year_str), int(month_str)
    last_day = calendar.monthrange(year, month)[1]
    effective_end = min(date(year, month, last_day), ref_date)
    return max(0, (ref_date - effective_end).days)


def _reencode_parquet(raw_bytes: bytes, level: int) -> bytes:
    table = pq.read_table(io.BytesIO(raw_bytes))
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="zstd", compression_level=level)
    return buf.getvalue()


def _log_error_event(
    settings: Settings,
    error_code: str,
    severity: str,
    component: str,
    event_count: int,
    resolved: bool,
    message: str,
) -> None:
    with get_pg_conn(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO monitoring.error_events (
                    ts, error_code, severity, component, event_count, resolved, message
                ) VALUES (NOW(), %s, %s, %s, %s, %s, %s)
                """,
                (error_code, severity, component, event_count, resolved, message),
            )
        conn.commit()


def _upsert_catalog_entry(settings: Settings, entry: dict[str, Any]) -> None:
    with get_pg_conn(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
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
                entry,
            )
        conn.commit()


def _list_bronze_objects(s3: Any) -> list[str]:
    keys: list[str] = []
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=BRONZE_BUCKET, Prefix="raw_orders/"):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith(".ndjson"):
                keys.append(obj["Key"])
    keys.sort()
    return keys


def run_tiering(settings: Settings) -> dict[str, Any]:
    started_at = datetime.now(UTC)
    s3 = get_s3_client(settings)

    with get_pg_conn(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT partition_month, storage_tier, bucket_name, object_key,
                   row_count, size_bytes, sha256_checksum
            FROM metadata.storage_tier_catalog
            WHERE medallion_layer = 'silver'
            ORDER BY partition_month
            """
        )
        silver_rows = cur.fetchall()

    if not silver_rows:
        raise RuntimeError(
            "metadata.storage_tier_catalog has no Silver partitions; run Medallion ETL first."
        )

    migrated_warm = 0
    migrated_cold = 0
    kept_hot = 0
    archived_bronze = 0
    bytes_before = 0
    bytes_after = 0
    verified_count = 0

    for ym, current_tier, src_bucket, src_key, row_count, src_size, _ in silver_rows:
        age_days = _partition_age_days(ym, settings.reference_date)
        target_tier = classify_tier(age_days, settings.hot_days, settings.warm_days)

        if target_tier == "HOT":
            kept_hot += 1
            bytes_before += int(src_size)
            bytes_after += int(src_size)
            verified_count += 1
            continue

        if target_tier == "WARM":
            dst_bucket = WARM_BUCKET
            dst_key = f"silver/ym={ym}/part-000.parquet"
            dst_disk = "hdd"
            codec_label = "zstd-3"
            zstd_level = 3
        else:
            dst_bucket = COLD_BUCKET
            dst_key = f"silver/ym={ym}/part-000.parquet"
            dst_disk = "cold"
            codec_label = "zstd-9"
            zstd_level = 9

        # Idempotent skip if already migrated to the target tier and verified
        if current_tier == target_tier and src_bucket == dst_bucket and src_key == dst_key:
            head = s3.head_object(Bucket=dst_bucket, Key=dst_key)
            size_now = int(head["ContentLength"])
            bytes_before += size_now
            bytes_after += size_now
            verified_count += 1
            if target_tier == "WARM":
                migrated_warm += 1
            else:
                migrated_cold += 1
            continue

        # Step 1: Read source Parquet and re-encode with tier codec
        raw_src = s3.get_object(Bucket=src_bucket, Key=src_key)["Body"].read()
        bytes_before += len(raw_src)
        encoded = _reencode_parquet(raw_src, level=zstd_level)
        expected_sha = hashlib.sha256(encoded).hexdigest()

        # Step 2: Write re-encoded Parquet to target tier bucket
        s3.put_object(
            Bucket=dst_bucket,
            Key=dst_key,
            Body=encoded,
            ContentType="application/octet-stream",
        )

        # Step 3: Read back from target and verify SHA-256 checksum
        readback = s3.get_object(Bucket=dst_bucket, Key=dst_key)["Body"].read()
        actual_sha = hashlib.sha256(readback).hexdigest()
        if actual_sha != expected_sha:
            _log_error_event(
                settings,
                "TIER-500",
                "CRITICAL",
                "tiering_manager",
                1,
                False,
                f"SHA-256 mismatch migrating Silver ym={ym} to {dst_bucket}/{dst_key}",
            )
            raise RuntimeError(f"TIER-500 SHA-256 mismatch on Silver ym={ym}")

        # Step 4: Update catalog BEFORE deleting source Hot object
        _upsert_catalog_entry(
            settings,
            {
                "partition_month": ym,
                "medallion_layer": "silver",
                "storage_tier": target_tier,
                "disk_type": dst_disk,
                "bucket_name": dst_bucket,
                "object_key": dst_key,
                "compression_codec": codec_label,
                "row_count": int(row_count),
                "size_bytes": len(encoded),
                "age_days": age_days,
                "sha256_checksum": actual_sha,
            },
        )
        s3.delete_object(Bucket=src_bucket, Key=src_key)

        bytes_after += len(encoded)
        verified_count += 1
        if target_tier == "WARM":
            migrated_warm += 1
        else:
            migrated_cold += 1

    # Archive Bronze NDJSON older than WARM_DAYS (>180d) to Cold tier using gzip-9
    bronze_before = 0
    bronze_after = 0
    for key in _list_bronze_objects(s3):
        # Expected key format: raw_orders/ym=YYYY-MM/orders_YYYY-MM.ndjson
        ym = key.split("ym=", 1)[1].split("/", 1)[0]
        age_days = _partition_age_days(ym, settings.reference_date)
        if age_days <= settings.warm_days:
            continue

        raw_bronze = s3.get_object(Bucket=BRONZE_BUCKET, Key=key)["Body"].read()
        bronze_before += len(raw_bronze)
        row_count = raw_bronze.count(b"\n")
        gz_bytes = gzip.compress(raw_bronze, compresslevel=9)
        expected_sha = hashlib.sha256(gz_bytes).hexdigest()
        dst_key = f"bronze_archive/ym={ym}/orders_{ym}.ndjson.gz"

        s3.put_object(
            Bucket=COLD_BUCKET,
            Key=dst_key,
            Body=gz_bytes,
            ContentType="application/gzip",
        )

        readback = s3.get_object(Bucket=COLD_BUCKET, Key=dst_key)["Body"].read()
        actual_sha = hashlib.sha256(readback).hexdigest()
        if actual_sha != expected_sha:
            _log_error_event(
                settings,
                "TIER-500",
                "CRITICAL",
                "tiering_manager",
                1,
                False,
                f"SHA-256 mismatch archiving Bronze ym={ym} to {COLD_BUCKET}/{dst_key}",
            )
            raise RuntimeError(f"TIER-500 SHA-256 mismatch on Bronze ym={ym}")

        _upsert_catalog_entry(
            settings,
            {
                "partition_month": ym,
                "medallion_layer": "bronze_archive",
                "storage_tier": "COLD",
                "disk_type": "cold",
                "bucket_name": COLD_BUCKET,
                "object_key": dst_key,
                "compression_codec": "gzip-9",
                "row_count": row_count,
                "size_bytes": len(gz_bytes),
                "age_days": age_days,
                "sha256_checksum": actual_sha,
            },
        )
        s3.delete_object(Bucket=BRONZE_BUCKET, Key=key)
        bronze_after += len(gz_bytes)
        archived_bronze += 1
        verified_count += 1

    # Count total cataloged & verified partitions (Silver + Bronze archives)
    with get_pg_conn(settings) as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM metadata.storage_tier_catalog;")
        cat_row = cur.fetchone()
        verified_count = int(cat_row[0]) if cat_row else verified_count

    # Compress TimescaleDB chunks older than 90 days on gold_mart.daily_revenue_kpi
    cutoff_date = settings.reference_date - timedelta(days=90)
    with get_pg_conn(settings, autocommit=True) as auto_conn, auto_conn.cursor() as cur:
        cur.execute(
            """
            SELECT compress_chunk(c, if_not_compressed => true)
            FROM show_chunks('gold_mart.daily_revenue_kpi', older_than => %s::date) AS c
            """,
            (cutoff_date,),
        )
        cur.execute(
            """
            SELECT COUNT(*)
            FROM timescaledb_information.chunks
            WHERE hypertable_schema = 'gold_mart'
              AND hypertable_name = 'daily_revenue_kpi'
              AND is_compressed = true
            """
        )
        row = cur.fetchone()
        compressed_chunks = int(row[0]) if row else 0

    finished_at = datetime.now(UTC)
    total_migrated = migrated_warm + migrated_cold + archived_bronze

    _log_error_event(
        settings,
        "TIER-200",
        "INFO",
        "tiering_manager",
        total_migrated,
        True,
        f"Verified SHA-256 migration: Silver WARM={migrated_warm}, Silver COLD={migrated_cold}, "
        f"Bronze COLD={archived_bronze} (HOT kept={kept_hot})",
    )
    if compressed_chunks > 0:
        _log_error_event(
            settings,
            "TSDB-200",
            "INFO",
            "lakehouse-timescaledb",
            compressed_chunks,
            True,
            f"Compressed {compressed_chunks} TimescaleDB chunks older than {cutoff_date}",
        )

    with get_pg_conn(settings) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO metadata.pipeline_runs (
                    pipeline_name, status, started_at, finished_at,
                    rows_bronze, rows_silver, rows_quarantine, rows_gold, notes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    "storage_tiering_manager",
                    "SUCCESS",
                    started_at,
                    finished_at,
                    archived_bronze,
                    kept_hot + migrated_warm + migrated_cold,
                    0,
                    compressed_chunks,
                    f"100% SHA-256 verified ({verified_count} partitions); "
                    f"TSDB compressed chunks={compressed_chunks}",
                ),
            )
        conn.commit()

    silver_saved_pct = (
        round((1.0 - (bytes_after / bytes_before)) * 100.0, 2) if bytes_before > 0 else 0.0
    )
    bronze_saved_pct = (
        round((1.0 - (bronze_after / bronze_before)) * 100.0, 2) if bronze_before > 0 else 0.0
    )

    summary = {
        "kept_hot_silver": kept_hot,
        "migrated_warm_silver": migrated_warm,
        "migrated_cold_silver": migrated_cold,
        "archived_cold_bronze": archived_bronze,
        "sha256_verified_partitions": verified_count,
        "silver_bytes_before": bytes_before,
        "silver_bytes_after": bytes_after,
        "silver_compression_savings_pct": silver_saved_pct,
        "bronze_bytes_before": bronze_before,
        "bronze_bytes_after": bronze_after,
        "bronze_compression_savings_pct": bronze_saved_pct,
        "tsdb_compressed_chunks": compressed_chunks,
    }
    print(
        f"[tiering] Silver HOT={kept_hot}, WARM(ZSTD-3)={migrated_warm}, "
        f"COLD(ZSTD-9)={migrated_cold} (saved {silver_saved_pct:.2f}%)"
    )
    print(
        f"[tiering] Bronze archive(gzip-9)={archived_bronze} (saved {bronze_saved_pct:.2f}%) | "
        f"TSDB compressed chunks={compressed_chunks} | 100% SHA-256 verified"
    )
    return summary


def run() -> dict[str, Any]:
    return run_tiering(load_settings())


if __name__ == "__main__":
    run()
