"""CLI entrypoint for 3-tier storage lifecycle migration and multi-tier benchmarks."""

from __future__ import annotations

import json
import sys

from etl.benchmark_tiers import run_benchmarks
from etl.config import load_settings, wait_for_dependencies
from etl.tiering_manager import run_tiering


def main() -> int:
    settings = load_settings()
    print("[tier-runner] Waiting for SeaweedFS S3 and PostgreSQL/TimescaleDB...")
    wait_for_dependencies(settings)
    print("[tier-runner] Dependencies ready. Starting 3-tier migration & benchmark...")

    tiering_summary = run_tiering(settings)
    bench_summary = run_benchmarks(settings, tiering_summary=tiering_summary)

    print("[tier-runner] Completed summary:")
    print(json.dumps(bench_summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
