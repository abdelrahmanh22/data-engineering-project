"""Phase 3 pipeline: raw_data.earthquakes -> clean -> checks -> star schema -> checks.

Three steps (Kestra runs each as its own task; without --step both clean and load run):
  clean   1. Creates the analytics tables and views if they are missing (sql/03 and sql/04).
          2. Reads every row of raw_data.earthquakes (the raw layer is only read, never changed).
          3. Applies the cleaning rules in cleaning.py, logging rows before/after each rule.
          4. Runs the pre-load checks in quality.py. Any failure: log it and stop (exit code 1),
             nothing is written. All passed: replaces analytics.stg_earthquake (staging).
  load    5. In ONE transaction: empties the star schema tables, loads the dimensions and the
             fact table from staging, then runs the post-load checks in sql/quality_checks.sql.
             Any failure: roll back (the previous good data stays), log it and stop (exit 1).
  checks  6. Runs sql/quality_checks.sql again on the committed tables (read only).

Running it twice gives the same result (full reload), so it never creates duplicates.

Run inside Docker (see README):  docker compose run --rm transform
One step:                        docker compose run --rm transform --step clean
Only the post-load checks:       docker compose run --rm transform --step checks
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values

import cleaning
import quality
from quality import CheckResult

SQL_DIR = Path(os.getenv("SQL_DIR", "/app/sql"))
LOG_DIR = Path(os.getenv("LOG_DIR", "/app/logs"))

# Readable names for the magnitude scales USGS uses (codes not listed are stored as "other").
MAG_TYPE_NAMES = {
    "mb": "body-wave magnitude",
    "mb_lg": "body-wave magnitude (Lg wave)",
    "md": "duration magnitude",
    "mh": "magnitude computed by hand",
    "ml": "local (Richter) magnitude",
    "mlr": "local magnitude (regional)",
    "ms": "surface-wave magnitude",
    "mw": "moment magnitude",
    "mwb": "moment magnitude (body wave)",
    "mwr": "moment magnitude (regional)",
    "mww": "moment magnitude (W-phase)",
}

log = logging.getLogger("transform")


class QualityCheckFailed(Exception):
    """Raised when at least one data quality check fails."""


# ------------------------------------------------------------------ helpers

def connect() -> psycopg2.extensions.connection:
    """Connect to PostgreSQL. Inside Docker the host is the service name `postgres`."""
    return psycopg2.connect(
        host=os.getenv("PGHOST", "postgres"),
        port=int(os.getenv("PGPORT", "5432")),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=10,
    )


def run_sql_file(cur, name: str) -> None:
    cur.execute((SQL_DIR / name).read_text(encoding="utf-8"))


def to_db_rows(frame: pd.DataFrame) -> list[tuple]:
    """DataFrame -> list of tuples of plain Python values, with NaN/NaT turned into None (SQL NULL)."""
    clean = frame.astype(object).where(frame.notna(), None)
    return [tuple(v.item() if isinstance(v, np.generic) else v for v in row)
            for row in clean.itertuples(index=False, name=None)]


def log_checks(results: list[CheckResult], stage: str) -> bool:
    """Log every check; return True when all passed."""
    for r in results:
        level = logging.INFO if r.passed else logging.ERROR
        log.log(level, "%s check %-4s %s | threshold: %s | actual: %s",
                stage, "PASS" if r.passed else "FAIL", r.check_name, r.threshold, r.actual)
    failed = [r for r in results if not r.passed]
    log.info("%s checks: %d passed, %d failed", stage, len(results) - len(failed), len(failed))
    return not failed


def save_quality_log(conn, run_id: str, stage: str, results: list[CheckResult]) -> None:
    with conn, conn.cursor() as cur:
        execute_values(cur,
            "INSERT INTO analytics.quality_log (run_id, stage, check_name, threshold, actual, passed) VALUES %s",
            [(run_id, stage, r.check_name, r.threshold, r.actual, r.passed) for r in results])


# ------------------------------------------------------------------ steps

def read_raw(conn) -> pd.DataFrame:
    """Read the whole raw table (all versions of every event) as text."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM raw_data.earthquakes")
        columns = [d.name for d in cur.description]
        rows = cur.fetchall()
    conn.commit()
    return pd.DataFrame(rows, columns=columns)


def clean(raw: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Apply every cleaning rule in order and record before/after counts."""
    df = raw
    steps = []
    for step, (rule, func) in enumerate(cleaning.RULES, start=1):
        before = len(df)
        df, affected, note = func(df)
        steps.append({"step": step, "rule": rule, "rows_before": before, "rows_after": len(df),
                      "rows_affected": affected, "note": note})
        log.info("clean %d. %s: %d -> %d rows (affected %d) | %s",
                 step, rule, before, len(df), affected, note)
    return cleaning.to_clean_frame(df), steps


def build_dimensions(clean_df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Build the four dimensions with stable keys (sorted order -> same keys on every run)."""
    first = clean_df["event_time"].min().date()
    last = clean_df["event_time"].max().date()
    days = pd.date_range(first, last, freq="D")
    dim_date = pd.DataFrame({
        "date_key": days.strftime("%Y%m%d").astype(int),
        "full_date": days.date,
        "year": days.year,
        "quarter": days.quarter,
        "month": days.month,
        "month_name": days.strftime("%B"),
        "day_of_month": days.day,
        "day_of_week": days.isocalendar().day.to_numpy(),
        "day_name": days.strftime("%A"),
        "is_weekend": days.dayofweek >= 5,
    })

    regions = (clean_df[["region_name", "region_type"]].drop_duplicates()
               .sort_values("region_name").reset_index(drop=True))
    if regions["region_name"].duplicated().any():
        raise QualityCheckFailed("a region name has two different region types")
    regions.insert(0, "region_key", range(1, len(regions) + 1))

    codes = sorted(clean_df["mag_type"].unique())
    dim_mag_type = pd.DataFrame({
        "mag_type_key": range(1, len(codes) + 1),
        "mag_type_code": codes,
        "scale_name": [MAG_TYPE_NAMES.get(c, "other") for c in codes],
    })
    nets = sorted(clean_df["network"].unique())
    dim_network = pd.DataFrame({"network_key": range(1, len(nets) + 1), "network_code": nets})
    return {"dim_date": dim_date, "dim_region": regions, "dim_mag_type": dim_mag_type,
            "dim_network": dim_network}


def build_fact(clean_df: pd.DataFrame, dims: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Replace names by dimension keys and keep the fact columns in table order."""
    fact = clean_df.copy()
    fact["date_key"] = fact["event_time"].dt.strftime("%Y%m%d").astype(int)
    fact = fact.merge(dims["dim_region"][["region_key", "region_name"]], on="region_name", how="left")
    fact = fact.merge(dims["dim_mag_type"][["mag_type_key", "mag_type_code"]],
                      left_on="mag_type", right_on="mag_type_code", how="left")
    fact = fact.merge(dims["dim_network"][["network_key", "network_code"]],
                      left_on="network", right_on="network_code", how="left")
    return fact[[
        "event_id", "date_key", "region_key", "mag_type_key", "network_key", "event_time",
        "latitude", "longitude", "depth_km", "magnitude", "depth_class", "mag_band", "status",
        "place", "mag_error", "depth_error", "horizontal_error",
        "has_mag_error", "has_depth_error", "has_horizontal_error", "usgs_updated_at",
    ]]


def insert(cur, table: str, frame: pd.DataFrame) -> None:
    columns = ", ".join(frame.columns)
    execute_values(cur, f"INSERT INTO analytics.{table} ({columns}) VALUES %s", to_db_rows(frame),
                   page_size=2000)
    log.info("loaded analytics.%s: %d rows", table, len(frame))


def run_post_load_checks(cur) -> list[CheckResult]:
    run_sql_file(cur, "quality_checks.sql")
    return [CheckResult(name, threshold, actual, passed)
            for _, name, threshold, actual, passed in cur.fetchall()]


def load_and_check(conn, dims: dict[str, pd.DataFrame], fact: pd.DataFrame) -> list[CheckResult]:
    """Full reload + post-load checks in one transaction. Commit only if every check passes."""
    try:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE analytics.fact_earthquake, analytics.dim_date, analytics.dim_region, "
                        "analytics.dim_mag_type, analytics.dim_network")
            for name in ("dim_date", "dim_region", "dim_mag_type", "dim_network"):
                insert(cur, name, dims[name])
            insert(cur, "fact_earthquake", fact)
            results = run_post_load_checks(cur)
        if all(r.passed for r in results):
            conn.commit()
            log.info("load committed")
        else:
            conn.rollback()
            log.error("post-load checks failed: load ROLLED BACK, previous data kept")
        return results
    except Exception:
        conn.rollback()
        raise


# ------------------------------------------------------------------ entry point

def setup_logging(run_id: str) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"transform_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_{run_id[:8]}.log"
    formatter = logging.Formatter("%(asctime)s UTC | %(levelname)-7s | %(message)s", "%Y-%m-%d %H:%M:%S")
    formatter.converter = time.gmtime
    # INFO goes to stdout, WARNING/ERROR to stderr: Kestra shows stderr lines as warnings/errors.
    to_stdout = logging.StreamHandler(sys.stdout)
    to_stdout.addFilter(lambda record: record.levelno < logging.WARNING)
    to_stderr = logging.StreamHandler(sys.stderr)
    to_stderr.setLevel(logging.WARNING)
    handlers = [to_stdout, to_stderr, logging.FileHandler(log_file, encoding="utf-8")]
    for handler in handlers:
        handler.setFormatter(formatter)
    logging.basicConfig(level=logging.INFO, handlers=handlers)
    return log_file


STAGING_COLUMNS = [
    "event_id", "event_time", "latitude", "longitude", "depth_km", "magnitude", "mag_type",
    "network", "status", "place", "region_name", "region_type", "depth_class", "mag_band",
    "mag_error", "depth_error", "horizontal_error",
    "has_mag_error", "has_depth_error", "has_horizontal_error", "usgs_updated_at",
]


def step_clean(conn, run_id: str) -> None:
    """Step 'clean': raw -> cleaning rules -> pre-load checks -> analytics.stg_earthquake.

    The staging table is replaced (TRUNCATE + INSERT in one transaction) only when every
    pre-load check passes; on failure nothing is written and the step exits with code 1.
    """
    raw = read_raw(conn)
    log.info("read raw_data.earthquakes: %d rows, %d distinct ids",
             len(raw), raw["id"].nunique() if "id" in raw else 0)

    pre = quality.check_raw_input(raw)
    if not all(r.passed for r in pre):
        save_quality_log(conn, run_id, "pre-load", pre)
        log_checks(pre, "pre-load")
        raise QualityCheckFailed("raw input is incomplete")

    clean_df, steps = clean(raw)
    with conn, conn.cursor() as cur:
        execute_values(cur, "INSERT INTO analytics.cleaning_log (run_id, step, rule, rows_before, "
                            "rows_after, rows_affected, note) VALUES %s",
                       [(run_id, s["step"], s["rule"], s["rows_before"], s["rows_after"],
                         s["rows_affected"], s["note"][:1000]) for s in steps])

    pre += quality.check_clean_frame(clean_df)
    save_quality_log(conn, run_id, "pre-load", pre)
    if not log_checks(pre, "pre-load"):
        raise QualityCheckFailed("pre-load checks failed: nothing was loaded")

    with conn, conn.cursor() as cur:
        cur.execute("TRUNCATE analytics.stg_earthquake")
        execute_values(cur, f"INSERT INTO analytics.stg_earthquake ({', '.join(STAGING_COLUMNS)}) VALUES %s",
                       to_db_rows(clean_df[STAGING_COLUMNS]), page_size=2000)
    log.info("staged %d clean rows in analytics.stg_earthquake", len(clean_df))


def read_staging(conn) -> pd.DataFrame:
    """Read the staged clean rows back with the types the star schema needs."""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(STAGING_COLUMNS)} FROM analytics.stg_earthquake ORDER BY event_id")
        rows = cur.fetchall()
    conn.commit()
    df = pd.DataFrame(rows, columns=STAGING_COLUMNS)
    for column in ("event_time", "usgs_updated_at"):
        df[column] = pd.to_datetime(df[column], utc=True)
    for column in ("latitude", "longitude", "depth_km", "magnitude", "mag_error", "depth_error", "horizontal_error"):
        df[column] = pd.to_numeric(df[column])
    for column in ("has_mag_error", "has_depth_error", "has_horizontal_error"):
        df[column] = df[column].astype(bool)
    return df


def step_load(conn, run_id: str) -> tuple[int, int, int]:
    """Step 'load': staging -> star schema in ONE transaction, post-load checks before commit."""
    clean_df = read_staging(conn)
    if clean_df.empty:
        raise QualityCheckFailed("analytics.stg_earthquake is empty: run the clean step first")
    dims = build_dimensions(clean_df)
    fact = build_fact(clean_df, dims)
    post = load_and_check(conn, dims, fact)
    save_quality_log(conn, run_id, "post-load", post)
    if not log_checks(post, "post-load"):
        raise QualityCheckFailed("post-load checks failed: load rolled back")
    return len(fact), len(dims["dim_region"]), len(dims["dim_date"])


def step_checks(conn, run_id: str) -> None:
    """Step 'checks': run sql/quality_checks.sql on the committed tables (read only)."""
    with conn.cursor() as cur:
        results = run_post_load_checks(cur)
    conn.rollback()
    save_quality_log(conn, run_id, "post-load", results)
    if not log_checks(results, "post-load"):
        raise QualityCheckFailed("post-load checks failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Clean raw earthquakes and load the star schema")
    parser.add_argument("--step", choices=["all", "clean", "load", "checks"], default="all",
                        help="all (default) = clean + load; clean, load and checks run one step "
                             "(the Kestra flow runs them as separate tasks)")
    parser.add_argument("--checks-only", action="store_true", help="same as --step checks")
    args = parser.parse_args(argv)
    step = "checks" if args.checks_only else args.step

    run_id = str(uuid.uuid4())
    log_file = setup_logging(run_id)
    started = time.perf_counter()
    log.info("run %s started (step: %s), log file %s", run_id, step, log_file.name)

    conn = connect()
    try:
        with conn, conn.cursor() as cur:
            run_sql_file(cur, "03_analytics_schema.sql")
            run_sql_file(cur, "04_analytics_views.sql")
        log.info("analytics schema and views ready")

        if step == "checks":
            step_checks(conn, run_id)
            log.info("run %s finished: all post-load checks passed", run_id)
            return 0
        if step in ("all", "clean"):
            step_clean(conn, run_id)
        if step in ("all", "load"):
            rows, regions, days = step_load(conn, run_id)
            log.info("run %s finished: clean %d rows loaded (%d regions, %d days) in %.1f s",
                     run_id, rows, regions, days, time.perf_counter() - started)
        else:
            log.info("run %s finished: clean step done in %.1f s", run_id, time.perf_counter() - started)
        return 0

    except QualityCheckFailed as exc:
        log.error("PIPELINE STOPPED: %s (run %s)", exc, run_id)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
