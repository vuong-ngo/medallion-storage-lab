"""Multi-tier query latency, federated DuckDB SQL, and on-premise TCO benchmark."""

from __future__ import annotations

import json
import statistics
import time
from datetime import UTC, datetime
from typing import Any

import duckdb

from etl.config import Settings, configure_duckdb_s3, get_pg_conn, load_settings

TIER_TCO_USD_PER_TB_MONTH = {
    "HOT": 80.0,
    "WARM": 22.0,
    "COLD": 6.0,
}

MEASURED_RUNS = 5


def _measure_query(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    runs: int = MEASURED_RUNS,
) -> tuple[float, tuple[Any, ...]]:
    # Warm-up run to stabilize S3 connection pool & metadata cache
    warmup_res = con.execute(sql).fetchone()
    assert warmup_res is not None

    timings_ms: list[float] = []
    last_res = warmup_res
    for _ in range(runs):
        t0 = time.perf_counter()
        res = con.execute(sql).fetchone()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert res is not None
        timings_ms.append(elapsed_ms)
        last_res = res

    return round(statistics.median(timings_ms), 2), last_res


def run_benchmarks(
    settings: Settings,
    tiering_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with get_pg_conn(settings) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT storage_tier, medallion_layer, COUNT(*), SUM(row_count), SUM(size_bytes)
            FROM metadata.storage_tier_catalog
            GROUP BY storage_tier, medallion_layer
            ORDER BY storage_tier, medallion_layer
            """
        )
        catalog_rows = cur.fetchall()

        cur.execute("SELECT SUM(gross_revenue) FROM gold_mart.daily_revenue_kpi;")
        gold_rev_row = cur.fetchone()
        expected_gold_revenue = float(gold_rev_row[0]) if gold_rev_row and gold_rev_row[0] else 0.0

    silver_bytes_by_tier = {"HOT": 0, "WARM": 0, "COLD": 0}
    total_bytes_by_tier = {"HOT": 0, "WARM": 0, "COLD": 0}
    for tier, layer, _, _, sz in catalog_rows:
        sz_int = int(sz or 0)
        total_bytes_by_tier[tier] = total_bytes_by_tier.get(tier, 0) + sz_int
        if layer == "silver":
            silver_bytes_by_tier[tier] = silver_bytes_by_tier.get(tier, 0) + sz_int

    con = duckdb.connect(":memory:")
    configure_duckdb_s3(con, settings)

    hot_glob = "s3://lakehouse-silver/clean_orders/ym=*/*.parquet"
    warm_glob = "s3://tier-warm/silver/ym=*/*.parquet"
    cold_glob = "s3://tier-cold/silver/ym=*/*.parquet"

    queries = [
        (
            "hot_tier_revenue_scan",
            "HOT",
            f"SELECT COUNT(*), ROUND(SUM(gross_amount), 2) FROM read_parquet('{hot_glob}')",
            silver_bytes_by_tier["HOT"],
            TIER_TCO_USD_PER_TB_MONTH["HOT"],
            "Snappy Parquet on SeaweedFS ssd / hot-nvme",
        ),
        (
            "warm_tier_revenue_scan",
            "WARM",
            f"SELECT COUNT(*), ROUND(SUM(gross_amount), 2) FROM read_parquet('{warm_glob}')",
            silver_bytes_by_tier["WARM"],
            TIER_TCO_USD_PER_TB_MONTH["WARM"],
            "ZSTD-3 Parquet on SeaweedFS hdd / warm-hdd",
        ),
        (
            "cold_tier_revenue_scan",
            "COLD",
            f"SELECT COUNT(*), ROUND(SUM(gross_amount), 2) FROM read_parquet('{cold_glob}')",
            silver_bytes_by_tier["COLD"],
            TIER_TCO_USD_PER_TB_MONTH["COLD"],
            "ZSTD-9 Parquet on SeaweedFS cold / cold-archive",
        ),
        (
            "federated_3tier_revenue_union",
            "FEDERATED",
            f"""
            SELECT COUNT(*), ROUND(SUM(gross_amount), 2)
            FROM (
                SELECT gross_amount FROM read_parquet('{hot_glob}')
                UNION ALL
                SELECT gross_amount FROM read_parquet('{warm_glob}')
                UNION ALL
                SELECT gross_amount FROM read_parquet('{cold_glob}')
            ) AS all_tiers
            """,
            sum(silver_bytes_by_tier.values()),
            0.0,
            "Single DuckDB federated SQL spanning HOT + WARM + COLD buckets",
        ),
    ]

    bench_results: list[dict[str, Any]] = []
    for query_name, tier, sql, stored_bytes, unit_tco, notes in queries:
        latency_ms, (row_cnt, rev_sum) = _measure_query(con, sql)
        bench_results.append(
            {
                "query_name": query_name,
                "storage_tier": tier,
                "latency_ms": latency_ms,
                "rows_scanned": int(row_cnt),
                "revenue_sum": float(rev_sum),
                "bytes_stored": stored_bytes,
                "monthly_tco_usd_per_tb": unit_tco,
                "notes": notes,
            }
        )
    con.close()

    fed = next(r for r in bench_results if r["storage_tier"] == "FEDERATED")
    if abs(fed["revenue_sum"] - expected_gold_revenue) > 0.05:
        raise AssertionError(
            f"Federated revenue ({fed['revenue_sum']}) != Gold ({expected_gold_revenue})"
        )

    # Compute On-Premise TCO comparison (normalized to 100 TB enterprise dataset)
    total_tiered_bytes = sum(total_bytes_by_tier.values())
    if total_tiered_bytes > 0:
        weighted_tco_per_tb = sum(
            (total_bytes_by_tier[t] / total_tiered_bytes) * TIER_TCO_USD_PER_TB_MONTH[t]
            for t in ("HOT", "WARM", "COLD")
        )
    else:
        weighted_tco_per_tb = TIER_TCO_USD_PER_TB_MONTH["HOT"]

    all_hot_cost_100tb = 100.0 * TIER_TCO_USD_PER_TB_MONTH["HOT"]
    tiered_cost_100tb = 100.0 * weighted_tco_per_tb
    tco_savings_pct = round((1.0 - (tiered_cost_100tb / all_hot_cost_100tb)) * 100.0, 2)
    fed["monthly_tco_usd_per_tb"] = round(weighted_tco_per_tb, 2)

    with get_pg_conn(settings) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE metadata.tier_benchmark RESTART IDENTITY;")
            cur.executemany(
                """
                INSERT INTO metadata.tier_benchmark (
                    query_name, storage_tier, latency_ms, rows_scanned,
                    bytes_stored, monthly_tco_usd_per_tb, notes
                ) VALUES (
                    %(query_name)s, %(storage_tier)s, %(latency_ms)s, %(rows_scanned)s,
                    %(bytes_stored)s, %(monthly_tco_usd_per_tb)s, %(notes)s
                )
                """,
                bench_results,
            )

            summary_updates = [
                ("tier_hot_bytes", total_bytes_by_tier["HOT"], None, "bytes"),
                ("tier_warm_bytes", total_bytes_by_tier["WARM"], None, "bytes"),
                ("tier_cold_bytes", total_bytes_by_tier["COLD"], None, "bytes"),
                ("tier_blended_tco_usd_per_tb", round(weighted_tco_per_tb, 2), None, "USD/TB/mo"),
                ("tier_tco_savings_pct", tco_savings_pct, None, "%"),
                ("federated_query_ms", fed["latency_ms"], None, "ms"),
                ("federated_rows_scanned", fed["rows_scanned"], None, "rows"),
                ("federated_total_revenue", fed["revenue_sum"], None, "USD"),
            ]
            if tiering_summary is not None:
                if tiering_summary["silver_compression_savings_pct"] > 0:
                    summary_updates.append(
                        (
                            "tier_compression_savings_pct",
                            tiering_summary["silver_compression_savings_pct"],
                            None,
                            "%",
                        )
                    )
                summary_updates.extend(
                    [
                        (
                            "sha256_verified_partitions",
                            tiering_summary["sha256_verified_partitions"],
                            None,
                            "partitions",
                        ),
                        (
                            "tsdb_compressed_chunks",
                            tiering_summary["tsdb_compressed_chunks"],
                            None,
                            "chunks",
                        ),
                    ]
                )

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
                summary_updates,
            )
        conn.commit()

    snapshot = {
        "completed_at": datetime.now(UTC).isoformat(),
        "benchmarks": bench_results,
        "bytes_by_tier": total_bytes_by_tier,
        "tco_model_100tb": {
            "all_hot_usd_per_month": round(all_hot_cost_100tb, 2),
            "tiered_usd_per_month": round(tiered_cost_100tb, 2),
            "blended_usd_per_tb_month": round(weighted_tco_per_tb, 2),
            "tco_savings_pct": tco_savings_pct,
        },
        "tiering_summary": tiering_summary,
    }
    settings.metrics_dir.mkdir(parents=True, exist_ok=True)
    (settings.metrics_dir / "tiering_metrics.json").write_text(
        json.dumps(snapshot, indent=2) + "\n",
        encoding="utf-8",
    )

    for r in bench_results:
        print(
            f"[bench] {r['storage_tier']:9s} | {r['latency_ms']:7.2f} ms | "
            f"rows={r['rows_scanned']:6,d} | rev=${r['revenue_sum']:13,.2f}"
        )
    print(
        f"[bench] TCO (100 TB): All-Hot=${all_hot_cost_100tb:,.2f}/mo -> "
        f"3-Tier=${tiered_cost_100tb:,.2f}/mo (savings={tco_savings_pct:.2f}%)"
    )
    return snapshot


def run() -> dict[str, Any]:
    return run_benchmarks(load_settings())


if __name__ == "__main__":
    run()
