"""Database access for the dashboard: read-only queries on the analytics layer, cached for 10 minutes.

Every session is opened with default_transaction_read_only=on, so the dashboard cannot change data
even by mistake. Connection settings come from the same .env values as the pipeline.
"""

from __future__ import annotations

import os

import pandas as pd
import psycopg2
import streamlit as st

CACHE_SECONDS = 600


class DatabaseUnavailable(RuntimeError):
    """The database cannot be reached, or the pipeline has not created the analytics tables yet."""


def _connect():
    return psycopg2.connect(
        host=os.getenv("PGHOST", "postgres"),
        port=int(os.getenv("PGPORT", "5432")),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
        connect_timeout=5,
        options="-c default_transaction_read_only=on",
    )


def _query(sql: str) -> pd.DataFrame:
    try:
        conn = _connect()
    except psycopg2.OperationalError as exc:
        raise DatabaseUnavailable("PostgreSQL is not reachable") from exc
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
            columns = [c.name for c in cur.description]
            rows = cur.fetchall()
    except psycopg2.errors.UndefinedTable as exc:
        raise DatabaseUnavailable("the analytics tables do not exist yet") from exc
    finally:
        conn.close()
    return pd.DataFrame(rows, columns=columns)


@st.cache_data(ttl=CACHE_SECONDS, show_spinner="Loading earthquakes…")
def load_events() -> pd.DataFrame:
    """One row per clean earthquake, with the dimension names (analytics.vw_dashboard_events)."""
    df = _query("""
        SELECT event_id, event_time, year, month, latitude, longitude, depth_km, magnitude,
               depth_class, mag_band, status, place, region_name, region_type, network_code
        FROM analytics.vw_dashboard_events
    """)
    if df.empty:
        return df
    df["event_time"] = pd.to_datetime(df["event_time"], utc=True)
    for column in ("latitude", "longitude", "depth_km", "magnitude"):
        df[column] = df[column].astype(float)
    for column in ("year", "month"):
        df[column] = df[column].astype(int)
    return df


@st.cache_data(ttl=CACHE_SECONDS, show_spinner=False)
def load_status() -> dict:
    """Pipeline facts for the header and "The data" tab: freshness, row counts, checks, cleaning steps."""
    counts = _query("""
        SELECT (SELECT count(*) FROM raw_data.earthquakes)                                   AS raw_rows,
               (SELECT max(finished_at) FROM raw_data.ingestion_log WHERE status = 'success') AS last_ingestion,
               (SELECT max(checked_at) FROM analytics.quality_log)                            AS last_checks
    """).iloc[0]
    checks = _query("""
        WITH latest AS (
            SELECT DISTINCT ON (stage) stage, run_id
            FROM analytics.quality_log
            ORDER BY stage, checked_at DESC
        )
        SELECT q.stage, count(*) AS total, count(*) FILTER (WHERE q.passed) AS passed
        FROM analytics.quality_log q
        JOIN latest l ON l.stage = q.stage AND l.run_id = q.run_id
        GROUP BY q.stage
    """).set_index("stage")
    cleaning = _query("""
        SELECT step, rule, rows_before, rows_after, rows_affected
        FROM analytics.cleaning_log
        WHERE run_id = (SELECT run_id FROM analytics.cleaning_log ORDER BY logged_at DESC LIMIT 1)
        ORDER BY step
    """)
    missing = _query("""
        SELECT round(100.0 * avg((NOT has_mag_error)::int), 2)        AS mag_error,
               round(100.0 * avg((NOT has_depth_error)::int), 2)      AS depth_error,
               round(100.0 * avg((NOT has_horizontal_error)::int), 2) AS horizontal_error
        FROM analytics.fact_earthquake
    """).iloc[0]

    def stage(name: str) -> tuple[int, int]:
        if name not in checks.index:
            return 0, 0
        return int(checks.loc[name, "passed"]), int(checks.loc[name, "total"])

    return {
        "raw_rows": int(counts["raw_rows"]),
        "last_ingestion": counts["last_ingestion"],
        "last_checks": counts["last_checks"],
        "pre_load": stage("pre-load"),
        "post_load": stage("post-load"),
        "cleaning": cleaning,
        "missing_pct": {k: float(v) for k, v in missing.items() if v is not None},
    }


def clear_cache() -> None:
    """Forget cached results, so the next page load reads the database again (after a Kestra run)."""
    load_events.clear()
    load_status.clear()
