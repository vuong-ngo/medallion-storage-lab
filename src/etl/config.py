"""Shared configuration, S3/PostgreSQL/DuckDB clients, and readiness helpers."""

from __future__ import annotations

import os
import socket
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import boto3
import duckdb
import psycopg
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError


@dataclass(frozen=True)
class Settings:
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    pg_host: str
    pg_port: int
    pg_db: str
    pg_user: str
    pg_password: str
    hot_days: int
    warm_days: int
    reference_date: date
    metrics_dir: Path


def load_settings() -> Settings:
    return Settings(
        s3_endpoint=os.getenv("S3_ENDPOINT", "http://seaweed-s3:8333"),
        s3_access_key=os.getenv("S3_ACCESS_KEY", "replace_with_s3_access_key"),
        s3_secret_key=os.getenv("S3_SECRET_KEY", "replace_with_s3_secret_key"),
        pg_host=os.getenv("POSTGRES_HOST", "lakehouse-timescaledb"),
        pg_port=int(os.getenv("POSTGRES_PORT", "5432")),
        pg_db=os.getenv("POSTGRES_DB", "lakehouse"),
        pg_user=os.getenv("POSTGRES_USER", "lakehouse_admin"),
        pg_password=os.getenv("POSTGRES_PASSWORD", "replace_with_db_password"),
        hot_days=int(os.getenv("HOT_DAYS", "30")),
        warm_days=int(os.getenv("WARM_DAYS", "180")),
        reference_date=date.fromisoformat(os.getenv("REFERENCE_DATE", "2026-12-22")),
        metrics_dir=Path(os.getenv("METRICS_DIR", "/app/metrics")),
    )


def get_s3_client(settings: Settings) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def get_pg_conn(settings: Settings, *, autocommit: bool = False) -> psycopg.Connection[Any]:
    return psycopg.connect(
        host=settings.pg_host,
        port=settings.pg_port,
        dbname=settings.pg_db,
        user=settings.pg_user,
        password=settings.pg_password,
        autocommit=autocommit,
    )


def configure_duckdb_s3(con: duckdb.DuckDBPyConnection, settings: Settings) -> None:
    endpoint = settings.s3_endpoint.replace("http://", "").replace("https://", "")
    use_ssl = "true" if settings.s3_endpoint.startswith("https://") else "false"
    con.execute("LOAD httpfs;")
    con.execute(f"SET s3_endpoint='{endpoint}';")
    con.execute(f"SET s3_access_key_id='{settings.s3_access_key}';")
    con.execute(f"SET s3_secret_access_key='{settings.s3_secret_key}';")
    con.execute("SET s3_region='us-east-1';")
    con.execute("SET s3_url_style='path';")
    con.execute(f"SET s3_use_ssl={use_ssl};")


def classify_tier(age_days: int, hot_days: int, warm_days: int) -> str:
    if age_days <= hot_days:
        return "HOT"
    if age_days <= warm_days:
        return "WARM"
    return "COLD"


def _wait_tcp(host: str, port: int, timeout_s: int) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=2):
                return
        except OSError:
            time.sleep(1)
    raise TimeoutError(f"Timed out waiting for TCP {host}:{port}")


def wait_for_dependencies(settings: Settings, timeout_s: int = 60) -> None:
    s3_host_port = settings.s3_endpoint.replace("http://", "").replace("https://", "")
    s3_host, s3_port_str = s3_host_port.split(":", 1)
    _wait_tcp(s3_host, int(s3_port_str), timeout_s)
    _wait_tcp(settings.pg_host, settings.pg_port, timeout_s)

    s3 = get_s3_client(settings)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            s3.head_bucket(Bucket="lakehouse-bronze")
            break
        except (BotoCoreError, ClientError):
            time.sleep(1)
    else:
        raise TimeoutError("Timed out waiting for SeaweedFS bucket 'lakehouse-bronze'")

    while time.monotonic() < deadline:
        try:
            with get_pg_conn(settings) as conn, conn.cursor() as cur:
                cur.execute("SELECT 1;")
            return
        except psycopg.Error:
            time.sleep(1)
    raise TimeoutError("Timed out waiting for PostgreSQL/TimescaleDB readiness")
