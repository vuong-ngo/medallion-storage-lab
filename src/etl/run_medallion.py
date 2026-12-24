"""CLI entrypoint for Bronze generation + Medallion Silver/Quarantine/Gold ETL."""

from __future__ import annotations

import json
import sys

from etl.config import load_settings, wait_for_dependencies
from etl.generate_revenue import generate_bronze_dataset
from etl.medallion_etl import run_medallion_etl


def main() -> int:
    settings = load_settings()
    print("[runner] Waiting for SeaweedFS S3 and PostgreSQL/TimescaleDB...")
    wait_for_dependencies(settings)
    print("[runner] Dependencies are ready. Starting revenue Medallion pipeline...")

    gen_summary = generate_bronze_dataset(settings)
    etl_summary = run_medallion_etl(settings)

    print("[runner] Pipeline summary:")
    print(json.dumps({"generate": gen_summary, "etl": etl_summary}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
