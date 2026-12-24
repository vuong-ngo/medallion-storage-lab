"""Deterministic 24-month e-commerce revenue generator -> SeaweedFS Bronze."""

from __future__ import annotations

import calendar
import json
import random
from datetime import datetime
from typing import Any

from etl.config import Settings, get_s3_client, load_settings

BRONZE_BUCKET = "lakehouse-bronze"
TOTAL_ORDERS = 60_000
NUM_MONTHS = 24
ORDERS_PER_MONTH = TOTAL_ORDERS // NUM_MONTHS
SEED = 42

CATEGORIES: list[tuple[str, float, float, float]] = [
    ("Electronics", 0.24, 120.0, 950.0),
    ("Home & Kitchen", 0.19, 35.0, 320.0),
    ("Apparel", 0.18, 18.0, 140.0),
    ("Sports", 0.14, 25.0, 260.0),
    ("Beauty", 0.13, 12.0, 110.0),
    ("Books", 0.12, 8.0, 65.0),
]

REGIONS: list[tuple[str, float]] = [
    ("South", 0.32),
    ("North", 0.28),
    ("Central", 0.18),
    ("Mekong", 0.12),
    ("Highlands", 0.10),
]

PAYMENT_METHODS = ["credit_card", "e_wallet", "bank_transfer", "cod"]


def _month_sequence(ref_year: int, ref_month: int, count: int) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = ref_year, ref_month
    for _ in range(count):
        months.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()
    return months


def _weighted_choice(rng: random.Random, items: list[tuple[Any, ...]], weight_idx: int) -> Any:
    weights = [item[weight_idx] for item in items]
    return rng.choices(items, weights=weights, k=1)[0]


def generate_bronze_dataset(settings: Settings) -> dict[str, Any]:
    rng = random.Random(SEED)
    s3 = get_s3_client(settings)

    ref = settings.reference_date
    months = _month_sequence(ref.year, ref.month, NUM_MONTHS)
    customer_pool = [f"CUST-{i:05d}" for i in range(1, 8_501)]

    total_rows = 0
    total_bytes = 0
    order_seq = 1
    defect_plan = {
        "DQ-101": 0,
        "DQ-201": 0,
        "DQ-202": 0,
        "DQ-301": 0,
        "DQ-302": 0,
        "DQ-401": 0,
        "DQ-501": 0,
    }

    for year, month in months:
        ym = f"{year:04d}-{month:02d}"
        max_day = calendar.monthrange(year, month)[1]
        if year == ref.year and month == ref.month:
            max_day = min(max_day, ref.day)

        seasonal_mult = 1.18 if month in (11, 12) else (1.06 if month in (5, 6, 7) else 1.0)
        lines: list[str] = []
        valid_order_ids: list[str] = []

        for _ in range(ORDERS_PER_MONTH):
            cat_name, _, min_p, max_p = _weighted_choice(rng, CATEGORIES, 1)
            region_name, _ = _weighted_choice(rng, REGIONS, 1)
            day = rng.randint(1, max_day)
            hour = rng.randint(0, 23)
            minute = rng.randint(0, 59)
            second = rng.randint(0, 59)
            ts_str = datetime(year, month, day, hour, minute, second).strftime("%Y-%m-%dT%H:%M:%SZ")

            order_id = f"ORD-{year:04d}{month:02d}-{order_seq:06d}"
            order_seq += 1

            record: dict[str, Any] = {
                "order_id": order_id,
                "customer_id": rng.choice(customer_pool),
                "order_timestamp": ts_str,
                "category": cat_name,
                "region": region_name,
                "quantity": rng.choices([1, 2, 3, 4, 5], weights=[50, 25, 13, 8, 4], k=1)[0],
                "unit_price": round(rng.uniform(min_p, max_p) * seasonal_mult, 2),
                "payment_method": rng.choice(PAYMENT_METHODS),
                "batch_month": ym,
            }

            roll = rng.random()
            if roll < 0.010 and valid_order_ids:
                record["order_id"] = rng.choice(valid_order_ids)
                defect_plan["DQ-101"] += 1
            elif roll < 0.018:
                record["customer_id"] = None if rng.random() < 0.7 else "   "
                defect_plan["DQ-201"] += 1
            elif roll < 0.025:
                record["category"] = None if rng.random() < 0.7 else ""
                defect_plan["DQ-202"] += 1
            elif roll < 0.033:
                record["quantity"] = rng.choice([0, -1, -3])
                defect_plan["DQ-301"] += 1
            elif roll < 0.041:
                record["unit_price"] = rng.choice([0.0, -15.5, -99.99])
                defect_plan["DQ-302"] += 1
            elif roll < 0.046:
                record["order_timestamp"] = rng.choice(["2026-13-45T99:00:00Z", "invalid-ts"])
                defect_plan["DQ-401"] += 1
            elif roll < 0.050:
                record["category"] = f"  {cat_name.lower()}  "
                record["region"] = f" {region_name.upper()} "
                defect_plan["DQ-501"] += 1
                valid_order_ids.append(order_id)
            else:
                valid_order_ids.append(order_id)

            lines.append(json.dumps(record, separators=(",", ":")))

        payload = ("\n".join(lines) + "\n").encode("utf-8")
        key = f"raw_orders/ym={ym}/orders_{ym}.ndjson"
        s3.put_object(
            Bucket=BRONZE_BUCKET,
            Key=key,
            Body=payload,
            ContentType="application/x-ndjson",
        )
        total_rows += len(lines)
        total_bytes += len(payload)

    summary = {
        "bucket": BRONZE_BUCKET,
        "months": len(months),
        "rows_generated": total_rows,
        "bytes_written": total_bytes,
        "injected_defects": defect_plan,
    }
    print(
        f"[generate] Uploaded {len(months)} Bronze NDJSON files "
        f"({total_rows:,} rows, {total_bytes / (1024 * 1024):.2f} MB) -> s3://{BRONZE_BUCKET}/"
    )
    return summary


def run() -> dict[str, Any]:
    return generate_bronze_dataset(load_settings())


if __name__ == "__main__":
    run()
