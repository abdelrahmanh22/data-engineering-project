"""Ingestion (Phase 2, idempotent since Phase 4): USGS API -> raw_data.earthquakes in PostgreSQL.

What one run does:
  1. Creates the raw tables if they do not exist yet (sql/01_raw_schema.sql).
  2. For each month in the requested range:
       a. asks the API how many events the month has (/count),
       b. downloads the month as CSV (/query), retrying on temporary errors,
       c. checks the CSV has the 22 expected columns,
       d. UPSERTs every row untouched into raw_data.earthquakes (one row per event id; a row is
          replaced only by a newer USGS version) and writes one audit row into
          raw_data.ingestion_log, both in the same transaction.
  3. Stops at the first month that fails (earlier months stay loaded) and exits with code 1.

Running it twice on the same months gives the same table: no duplicate events.

Why one month at a time: the API returns at most 20,000 events per request, and our busiest
month (July 2025) has about 4,200 events at magnitude 2.5+.

Run inside Docker (see README):  docker compose run --rm ingest
Override the range:              docker compose run --rm ingest --start 2025-07 --end 2025-07
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import sys
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg2
import requests
from psycopg2.extras import execute_values

# --- configuration (all overridable through environment variables set in docker-compose.yml) ---
API_BASE_URL = os.getenv("USGS_API_URL", "https://earthquake.usgs.gov/fdsnws/event/1")
SCHEMA_FILE = Path(os.getenv("RAW_SCHEMA_FILE", "/app/sql/01_raw_schema.sql"))
LOG_DIR = Path(os.getenv("LOG_DIR", "/app/logs"))

API_MAX_EVENTS = 20_000                       # USGS limit per /query request
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}  # temporary errors worth retrying
MAX_ATTEMPTS = 3                              # 1 try + 2 retries
REQUEST_TIMEOUT_SECONDS = 60

# The 22 columns the API returns, in order. If USGS ever changes them, we stop instead of
# loading data into the wrong columns.
EXPECTED_COLUMNS = [
    "time", "latitude", "longitude", "depth", "mag", "magType", "nst", "gap", "dmin", "rms",
    "net", "id", "updated", "place", "type", "horizontalError", "depthError", "magError",
    "magNst", "status", "locationSource", "magSource",
]
DB_COLUMNS = [c.lower() for c in EXPECTED_COLUMNS]

log = logging.getLogger("ingest")


class IngestionError(Exception):
    """A month could not be ingested. Carries what we know for the audit log."""

    def __init__(self, message: str, http_status: int | None = None, attempts: int = 0):
        super().__init__(message)
        self.http_status = http_status
        self.attempts = attempts


# --- months -------------------------------------------------------------------------------

def parse_month(text: str) -> date:
    """Turn 'YYYY-MM' into the first day of that month."""
    try:
        return datetime.strptime(text, "%Y-%m").date()
    except ValueError:
        raise argparse.ArgumentTypeError(f"month must look like 2024-01, got {text!r}")


def next_month(month: date) -> date:
    """First day of the month after `month`."""
    return date(month.year + 1, 1, 1) if month.month == 12 else date(month.year, month.month + 1, 1)


def month_range(start: date, end: date) -> list[date]:
    """All months from start to end, both included."""
    if start > end:
        raise ValueError(f"start month {start:%Y-%m} is after end month {end:%Y-%m}")
    months, current = [], start
    while current <= end:
        months.append(current)
        current = next_month(current)
    return months


# --- API ----------------------------------------------------------------------------------

def build_url(endpoint: str, month: date, min_magnitude: float) -> str:
    """Full request URL for one month. Stored with every row as source_url.

    starttime is inclusive and endtime is the first instant of the next month, so consecutive
    months do not overlap except for an event at exactly 00:00:00.000 UTC on the 1st
    (Phase 3 removes any such duplicate by id).
    """
    params = {
        "starttime": month.isoformat(),
        "endtime": next_month(month).isoformat(),
        "minmagnitude": min_magnitude,
    }
    if endpoint == "query":
        params = {"format": "csv", **params, "orderby": "time-asc"}
    return requests.Request("GET", f"{API_BASE_URL}/{endpoint}", params=params).prepare().url


def get_with_retry(url: str) -> tuple[requests.Response, int]:
    """GET a URL, retrying temporary failures with growing waits (2 s, then 4 s).

    Returns the final response and how many attempts it took. Raises IngestionError if the
    API cannot be reached or still answers with a temporary error after the last attempt.
    Permanent errors (e.g. 400 Bad Request, 404) are returned at once, without retrying.
    """
    last_status = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = requests.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
            last_status = response.status_code
            log.info("GET %s -> HTTP %s (attempt %d)", url, response.status_code, attempt)
            if response.status_code not in RETRY_STATUS_CODES:
                return response, attempt
        except requests.RequestException as exc:
            log.warning("GET %s failed on attempt %d: %s", url, attempt, exc)
        if attempt < MAX_ATTEMPTS:
            wait = 2 ** attempt
            log.info("retrying in %d s", wait)
            time.sleep(wait)
    raise IngestionError(f"no valid answer after {MAX_ATTEMPTS} attempts", last_status, MAX_ATTEMPTS)


def short_body(response: requests.Response) -> str:
    """First 200 characters of an error response on one line (error pages are often HTML)."""
    return " ".join(response.text.split())[:200]


def fetch_expected_count(month: date, min_magnitude: float) -> int:
    """How many events the API says the month has (its /count endpoint)."""
    url = build_url("count", month, min_magnitude)
    response, attempts = get_with_retry(url)
    if response.status_code != 200:
        raise IngestionError(
            f"/count answered HTTP {response.status_code}: {short_body(response)}",
            response.status_code, attempts,
        )
    return int(response.text.strip())


def parse_csv(text: str) -> list[list[str]]:
    """Split the API's CSV into rows, checking the header and the width of every row.

    The csv module handles quoted fields: `place` often contains a comma,
    e.g. "2 km SSE of Coto Norte, Puerto Rico".
    """
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader, None)
    if header != EXPECTED_COLUMNS:
        raise IngestionError(f"unexpected CSV header: {header}")
    rows = []
    for line_number, row in enumerate(reader, start=2):
        if len(row) != len(EXPECTED_COLUMNS):
            raise IngestionError(f"CSV line {line_number} has {len(row)} fields, expected 22")
        rows.append(row)
    return rows


# --- database -----------------------------------------------------------------------------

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


def apply_raw_schema(conn: psycopg2.extensions.connection) -> None:
    """Create the raw schema and tables if they are missing (safe to run every time)."""
    with conn, conn.cursor() as cur:
        cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
    log.info("raw schema ready (%s)", SCHEMA_FILE.name)


ID_INDEX = EXPECTED_COLUMNS.index("id")
UPDATED_INDEX = EXPECTED_COLUMNS.index("updated")

# UPSERT: a new id is inserted; an existing id is replaced only when USGS sends a newer
# "updated" time, so re-running a month never creates a second copy of an event.
# The CASE makes PostgreSQL check that both values are valid timestamps before comparing them.
UPSERT_SQL = """
INSERT INTO raw_data.earthquakes ({columns}) VALUES %s
ON CONFLICT (id) DO UPDATE SET {updates}, ingested_at = now()
WHERE CASE
        WHEN NOT pg_input_is_valid(EXCLUDED.updated, 'timestamptz') THEN false
        WHEN raw_data.earthquakes.updated IS NULL
          OR NOT pg_input_is_valid(raw_data.earthquakes.updated, 'timestamptz') THEN true
        ELSE EXCLUDED.updated::timestamptz > raw_data.earthquakes.updated::timestamptz
      END
RETURNING (xmax = 0) AS is_new
"""


def upsert_rows(cur, rows: list[list[str]], source_url: str, run_id: str) -> tuple[int, int]:
    """Write rows untouched (an empty CSV field becomes NULL) with INSERT ... ON CONFLICT.

    Returns (new rows, updated rows). Rows whose stored version is already current are
    skipped and not counted. If the same id appears twice in one download, only the copy
    with the latest "updated" is sent (one statement cannot change the same row twice).
    """
    latest: dict[str, list[str]] = {}
    for row in rows:
        current = latest.get(row[ID_INDEX])
        if current is None or row[UPDATED_INDEX] > current[UPDATED_INDEX]:
            latest[row[ID_INDEX]] = row
    values = [[value if value != "" else None for value in row] + [source_url, run_id]
              for row in latest.values()]
    if not values:
        return 0, 0
    all_columns = DB_COLUMNS + ["source_url", "run_id"]
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in all_columns if c != "id")
    sql = UPSERT_SQL.format(columns=", ".join(all_columns), updates=updates)
    results = execute_values(cur, sql, values, page_size=1000, fetch=True)
    new = sum(1 for (is_new,) in results if is_new)
    return new, len(results) - new


def write_log(cur, **entry) -> None:
    """Add one row to raw_data.ingestion_log."""
    columns = ", ".join(entry)
    placeholders = ", ".join(["%s"] * len(entry))
    cur.execute(f"INSERT INTO raw_data.ingestion_log ({columns}) VALUES ({placeholders})", list(entry.values()))


# --- one month ----------------------------------------------------------------------------

def ingest_month(conn, month: date, min_magnitude: float, run_id: str) -> tuple[int, int, int]:
    """Download one month and load it. Returns (new, updated, unchanged) row counts.
    Raises IngestionError on failure.

    The rows and their success log entry are committed together, so a month is either fully
    loaded or not loaded at all. A failure is logged in its own transaction.
    """
    url = build_url("query", month, min_magnitude)
    started_at = datetime.now(timezone.utc)
    clock = time.perf_counter()
    entry = {"run_id": run_id, "month": month, "source_url": url, "started_at": started_at}
    expected = None
    try:
        expected = fetch_expected_count(month, min_magnitude)
        if expected > API_MAX_EVENTS:
            raise IngestionError(f"{expected} events is above the API limit of {API_MAX_EVENTS}")

        response, attempts = get_with_retry(url)
        entry.update(http_status=response.status_code, attempts=attempts)
        if response.status_code not in (200, 204):
            raise IngestionError(
                f"/query answered HTTP {response.status_code}: {short_body(response)}",
                response.status_code, attempts,
            )
        # 204 No Content = the month has no events (the standard FDSN answer for "no data")
        rows = [] if response.status_code == 204 else parse_csv(response.content.decode("utf-8"))
        if not rows:
            log.warning("%s: the API returned 0 events", f"{month:%Y-%m}")
        if len(rows) != expected:
            # Not fatal: USGS can add or revise an event between the two requests.
            log.warning("%s: /count said %d but the CSV has %d rows", f"{month:%Y-%m}", expected, len(rows))

        with conn, conn.cursor() as cur:
            new, updated = upsert_rows(cur, rows, url, run_id)
            unchanged = len(rows) - new - updated
            write_log(
                cur, **entry, expected_rows=expected, rows_received=len(rows), rows_inserted=new,
                rows_updated=updated, rows_unchanged=unchanged,
                duration_seconds=round(time.perf_counter() - clock, 2), status="success",
                finished_at=datetime.now(timezone.utc),
            )
        log.info("%s: %d rows received (expected %d): %d new, %d updated, %d unchanged in %.2f s",
                 f"{month:%Y-%m}", len(rows), expected, new, updated, unchanged, time.perf_counter() - clock)
        return new, updated, unchanged

    except Exception as exc:
        conn.rollback()
        status = getattr(exc, "http_status", None) or entry.get("http_status")
        attempts = getattr(exc, "attempts", 0) or entry.get("attempts", 0)
        with conn, conn.cursor() as cur:
            write_log(
                cur, **{**entry, "http_status": status, "attempts": attempts}, expected_rows=expected,
                rows_received=None, rows_inserted=0,
                duration_seconds=round(time.perf_counter() - clock, 2), status="failed",
                error_message=f"{type(exc).__name__}: {exc}"[:1000],
                finished_at=datetime.now(timezone.utc),
            )
        raise


# --- entry point --------------------------------------------------------------------------

def setup_logging(run_id: str) -> Path:
    """Log to the console (shown by Docker) and to a file in logs/ (one file per run)."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOG_DIR / f"ingest_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_{run_id[:8]}.log"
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
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return log_file


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Load USGS earthquakes into raw_data.earthquakes")
    parser.add_argument("--start", type=parse_month, default=os.getenv("INGEST_START", "2024-01"),
                        help="first month, YYYY-MM (default: INGEST_START)")
    parser.add_argument("--end", type=parse_month, default=os.getenv("INGEST_END", "2025-12"),
                        help="last month, YYYY-MM, included (default: INGEST_END)")
    parser.add_argument("--min-magnitude", type=float, default=float(os.getenv("MIN_MAGNITUDE", "2.5")),
                        help="smallest magnitude to request (default: MIN_MAGNITUDE)")
    args = parser.parse_args(argv)
    if args.start > args.end:
        parser.error(f"--start {args.start:%Y-%m} is after --end {args.end:%Y-%m}")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    run_id = str(uuid.uuid4())
    log_file = setup_logging(run_id)
    months = month_range(args.start, args.end)
    log.info("run %s: %d month(s) %s..%s, magnitude >= %s, log file %s",
             run_id, len(months), f"{args.start:%Y-%m}", f"{args.end:%Y-%m}", args.min_magnitude, log_file.name)

    run_clock = time.perf_counter()
    totals = [0, 0, 0]  # new, updated, unchanged
    conn = connect()
    try:
        apply_raw_schema(conn)
        for month in months:
            try:
                for i, n in enumerate(ingest_month(conn, month, args.min_magnitude, run_id)):
                    totals[i] += n
            except Exception as exc:
                log.error("%s FAILED: %s. Stopping; months before it stay loaded.", f"{month:%Y-%m}", exc)
                log.info("run %s FAILED after %.1f s: %d new, %d updated so far",
                         run_id, time.perf_counter() - run_clock, totals[0], totals[1])
                return 1
        with conn.cursor() as cur:
            cur.execute("SELECT count(*), count(DISTINCT id) FROM raw_data.earthquakes")
            stored, distinct_ids = cur.fetchone()
        conn.commit()
    finally:
        conn.close()

    log.info("run %s finished: %d month(s): %d new, %d updated, %d unchanged in %.1f s",
             run_id, len(months), *totals, time.perf_counter() - run_clock)
    log.info("raw_data.earthquakes now holds %d rows for %d distinct events", stored, distinct_ids)
    return 0


if __name__ == "__main__":
    sys.exit(main())
