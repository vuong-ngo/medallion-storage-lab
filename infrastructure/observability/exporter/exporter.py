"""Docker container health & error-code Prometheus exporter with atomic gauge updates."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import docker
import psycopg
from prometheus_client import Gauge, start_http_server

EXPORTER_PORT = int(os.getenv("EXPORTER_PORT", "9108"))
SCRAPE_INTERVAL_S = int(os.getenv("SCRAPE_INTERVAL_S", "15"))
PG_HOST = os.getenv("POSTGRES_HOST", "lakehouse-timescaledb")
PG_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
PG_DB = os.getenv("POSTGRES_DB", "lakehouse")
PG_USER = os.getenv("POSTGRES_USER", "lakehouse_admin")
PG_PASSWORD = os.getenv("POSTGRES_PASSWORD", "replace_with_db_password")
PROJECT_NAME = os.getenv("COMPOSE_PROJECT_NAME", "medallion-storage-lab")

CONTAINER_UP = Gauge(
    "lakehouse_container_up",
    "Container running state (1=running, 0=stopped)",
    ["container", "service_group", "status", "health"],
)
CONTAINER_HEALTHY = Gauge(
    "lakehouse_container_healthy",
    "Container health state (1=healthy or clean exit 0, 0=unhealthy/error)",
    ["container", "service_group"],
)
CONTAINER_CPU = Gauge(
    "lakehouse_container_cpu_percent",
    "Container CPU utilization percentage",
    ["container", "service_group"],
)
CONTAINER_MEM_MB = Gauge(
    "lakehouse_container_memory_mb",
    "Container memory usage in MiB",
    ["container", "service_group"],
)
CONTAINER_RESTARTS = Gauge(
    "lakehouse_container_restarts_total",
    "Container restart count",
    ["container", "service_group"],
)
CONTAINER_EXIT_CODE = Gauge(
    "lakehouse_container_exit_code",
    "Last container exit code",
    ["container", "service_group"],
)
ERROR_EVENTS = Gauge(
    "lakehouse_error_events_total",
    "Aggregated standardized error events from monitoring.error_events",
    ["error_code", "severity", "component", "resolved"],
)
EXPORTER_SCRAPE_OK = Gauge(
    "lakehouse_exporter_scrape_ok",
    "Whether the last exporter collection cycle succeeded (1=ok, 0=error)",
)


@dataclass(frozen=True)
class ContainerSnapshot:
    name: str
    service_group: str
    status: str
    health: str
    cpu_percent: float
    memory_mb: float
    restart_count: int
    exit_code: int
    is_up: int
    is_healthy: int
    is_fault: int


def _classify_group(name: str) -> str:
    if name.startswith("seaweed-"):
        return "seaweedfs"
    if "timescaledb" in name or "postgres" in name:
        return "timescaledb"
    if "etl" in name:
        return "etl"
    if any(k in name for k in ("prometheus", "grafana", "exporter")):
        return "observability"
    return "other"


def _compute_cpu_mem(stats: dict[str, Any]) -> tuple[float, float]:
    cpu_stats = stats.get("cpu_stats", {})
    precpu_stats = stats.get("precpu_stats", {})
    cpu_delta = float(
        cpu_stats.get("cpu_usage", {}).get("total_usage", 0)
        - precpu_stats.get("cpu_usage", {}).get("total_usage", 0)
    )
    sys_delta = float(
        cpu_stats.get("system_cpu_usage", 0) - precpu_stats.get("system_cpu_usage", 0)
    )
    online_cpus = int(
        cpu_stats.get("online_cpus")
        or len(cpu_stats.get("cpu_usage", {}).get("percpu_usage") or [])
        or 1
    )
    cpu_pct = 0.0
    if sys_delta > 0.0 and cpu_delta > 0.0:
        cpu_pct = round((cpu_delta / sys_delta) * online_cpus * 100.0, 2)

    mem_stats = stats.get("memory_stats", {})
    usage = float(mem_stats.get("usage", 0))
    cache = float(mem_stats.get("stats", {}).get("cache", 0))
    mem_mb = round(max(0.0, usage - cache) / (1024.0 * 1024.0), 2)
    return cpu_pct, mem_mb


def _collect_containers(client: docker.DockerClient) -> list[ContainerSnapshot]:
    snapshots: list[ContainerSnapshot] = []
    containers = client.containers.list(all=True)
    for container in containers:
        labels = container.labels or {}
        if labels.get("com.docker.compose.project") != PROJECT_NAME:
            continue

        attrs = container.attrs
        state = attrs.get("State", {})
        status = str(state.get("Status", "unknown"))
        health_obj = state.get("Health")
        health = str(health_obj.get("Status", "none")) if isinstance(health_obj, dict) else "none"
        restart_count = int(attrs.get("RestartCount", 0))
        exit_code = int(state.get("ExitCode", 0))
        oom_killed = bool(state.get("OOMKilled", False))

        cpu_pct = 0.0
        mem_mb = 0.0
        if status == "running":
            try:
                stats = container.stats(stream=False)
                cpu_pct, mem_mb = _compute_cpu_mem(stats)
            except Exception:
                cpu_pct, mem_mb = 0.0, 0.0

        is_up = 1 if status == "running" else 0
        is_clean_init = status == "exited" and exit_code == 0 and not oom_killed
        is_healthy = 1 if (is_up == 1 and health in ("healthy", "none")) or is_clean_init else 0
        is_fault = (
            1
            if oom_killed
            or health == "unhealthy"
            or (status in ("exited", "dead") and exit_code != 0)
            else 0
        )

        snapshots.append(
            ContainerSnapshot(
                name=container.name,
                service_group=_classify_group(container.name),
                status=status,
                health=health,
                cpu_percent=cpu_pct,
                memory_mb=mem_mb,
                restart_count=restart_count,
                exit_code=exit_code,
                is_up=is_up,
                is_healthy=is_healthy,
                is_fault=is_fault,
            )
        )
    return snapshots


def _sync_timescaledb(
    snapshots: list[ContainerSnapshot],
    reported_unhealthy: set[tuple[str, str, int]],
) -> list[tuple[str, str, str, str, int]]:
    ts = datetime.now(UTC)
    error_rows: list[tuple[str, str, str, str, int]] = []
    try:
        with psycopg.connect(
            host=PG_HOST,
            port=PG_PORT,
            dbname=PG_DB,
            user=PG_USER,
            password=PG_PASSWORD,
            connect_timeout=5,
        ) as conn:
            with conn.cursor() as cur:
                if snapshots:
                    cur.executemany(
                        """
                        INSERT INTO monitoring.container_metrics (
                            ts, container_name, service_group, status, health,
                            cpu_percent, memory_mb, restart_count, exit_code
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (ts, container_name) DO NOTHING
                        """,
                        [
                            (
                                ts,
                                s.name,
                                s.service_group,
                                s.status,
                                s.health,
                                s.cpu_percent,
                                s.memory_mb,
                                s.restart_count,
                                s.exit_code,
                            )
                            for s in snapshots
                        ],
                    )

                for s in snapshots:
                    sig = (s.name, s.status, s.exit_code)
                    if s.is_fault == 1 and sig not in reported_unhealthy:
                        reported_unhealthy.add(sig)
                        cur.execute(
                            """
                            INSERT INTO monitoring.error_events (
                                ts, error_code, severity, component,
                                event_count, resolved, message
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                ts,
                                "CONT-ERR",
                                "ERROR",
                                s.name,
                                1,
                                False,
                                f"Container {s.name} state={s.status}, "
                                f"health={s.health}, exit_code={s.exit_code}",
                            ),
                        )

                cur.execute(
                    """
                    SELECT error_code, severity, component,
                           CASE WHEN resolved THEN 'true' ELSE 'false' END AS resolved_str,
                           SUM(event_count)::BIGINT
                    FROM monitoring.error_events
                    GROUP BY error_code, severity, component, resolved
                    """
                )
                error_rows = [
                    (str(r[0]), str(r[1]), str(r[2]), str(r[3]), int(r[4])) for r in cur.fetchall()
                ]
            conn.commit()
    except psycopg.Error as exc:
        print(f"[exporter] TimescaleDB sync warning: {exc}")
    return error_rows


def _apply_atomic_gauges(
    snapshots: list[ContainerSnapshot],
    error_rows: list[tuple[str, str, str, str, int]],
    prev_up_keys: set[tuple[str, str, str, str]],
    prev_basic_keys: set[tuple[str, str]],
    prev_err_keys: set[tuple[str, str, str, str]],
) -> tuple[
    set[tuple[str, str, str, str]],
    set[tuple[str, str]],
    set[tuple[str, str, str, str]],
]:
    # Set fresh values first, then prune only disappeared label sets (zero empty-scrape gaps).
    new_up_keys: set[tuple[str, str, str, str]] = set()
    new_basic_keys: set[tuple[str, str]] = set()
    for s in snapshots:
        up_key = (s.name, s.service_group, s.status, s.health)
        basic_key = (s.name, s.service_group)
        new_up_keys.add(up_key)
        new_basic_keys.add(basic_key)

        CONTAINER_UP.labels(*up_key).set(s.is_up)
        CONTAINER_HEALTHY.labels(*basic_key).set(s.is_healthy)
        CONTAINER_CPU.labels(*basic_key).set(s.cpu_percent)
        CONTAINER_MEM_MB.labels(*basic_key).set(s.memory_mb)
        CONTAINER_RESTARTS.labels(*basic_key).set(s.restart_count)
        CONTAINER_EXIT_CODE.labels(*basic_key).set(s.exit_code)

    for stale in prev_up_keys - new_up_keys:
        CONTAINER_UP.remove(*stale)
    for stale in prev_basic_keys - new_basic_keys:
        CONTAINER_HEALTHY.remove(*stale)
        CONTAINER_CPU.remove(*stale)
        CONTAINER_MEM_MB.remove(*stale)
        CONTAINER_RESTARTS.remove(*stale)
        CONTAINER_EXIT_CODE.remove(*stale)

    new_err_keys: set[tuple[str, str, str, str]] = set()
    for code, sev, comp, res_str, total in error_rows:
        err_key = (code, sev, comp, res_str)
        new_err_keys.add(err_key)
        ERROR_EVENTS.labels(*err_key).set(total)

    for stale in prev_err_keys - new_err_keys:
        ERROR_EVENTS.remove(*stale)

    return new_up_keys, new_basic_keys, new_err_keys


def main() -> None:
    print(f"[exporter] Starting Prometheus HTTP server on :{EXPORTER_PORT}")
    start_http_server(EXPORTER_PORT)

    client = docker.from_env()
    prev_up: set[tuple[str, str, str, str]] = set()
    prev_basic: set[tuple[str, str]] = set()
    prev_err: set[tuple[str, str, str, str]] = set()
    reported_unhealthy: set[tuple[str, str, int]] = set()

    while True:
        try:
            snapshots = _collect_containers(client)
            error_rows = _sync_timescaledb(snapshots, reported_unhealthy)
            prev_up, prev_basic, prev_err = _apply_atomic_gauges(
                snapshots, error_rows, prev_up, prev_basic, prev_err
            )
            EXPORTER_SCRAPE_OK.set(1)
        except Exception as exc:
            EXPORTER_SCRAPE_OK.set(0)
            print(f"[exporter] Collection cycle failed: {exc}")
        time.sleep(SCRAPE_INTERVAL_S)


if __name__ == "__main__":
    main()
