"""Phase 3 pre-load data quality checks (Python), run on the cleaned data before any insert.

If any check fails, the transform script logs every failure and stops with exit code 1, so
nothing is written to the analytics tables. The post-load checks are in sql/quality_checks.sql.
Rules and thresholds are documented in DATA_QUALITY.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import pandas as pd

from cleaning import LINEAGE_COLUMNS, RAW_COLUMNS

# ------------------------------------------------------------------ thresholds
LATITUDE_RANGE = (-90.0, 90.0)
LONGITUDE_RANGE = (-180.0, 180.0)
MAGNITUDE_RANGE = (2.5, 10.0)        # we request magnitude 2.5+; nothing on Earth reaches 10
DEPTH_RANGE_KM = (-10.0, 800.0)      # USGS measures from sea level; deepest quakes ~700 km
OPTIONAL_MISSING_MAX_PCT = 10.0      # error columns may be unreported, but not for most rows
EARLIEST_EVENT = pd.Timestamp("2000-01-01", tz="UTC")
REQUIRED_COLUMNS = [
    "event_id", "event_time", "latitude", "longitude", "depth_km", "magnitude", "mag_type",
    "network", "status", "place", "region_name", "region_type", "usgs_updated_at",
]
# Optional error column -> its flag (true = reported by USGS; false = not reported, value is 0).
OPTIONAL_COLUMNS = {
    "mag_error": "has_mag_error",
    "depth_error": "has_depth_error",
    "horizontal_error": "has_horizontal_error",
}
ALLOWED_STATUS = {"reviewed", "automatic"}


@dataclass
class CheckResult:
    """The outcome of one quality check, as logged and stored in analytics.quality_log."""

    check_name: str
    threshold: str
    actual: str
    passed: bool

    def __post_init__(self) -> None:
        self.passed = bool(self.passed)  # numpy booleans -> plain Python bool for the database


def check_raw_input(raw: pd.DataFrame) -> list[CheckResult]:
    """Completeness of the input: every expected raw column is present and rows exist."""
    missing = [c for c in RAW_COLUMNS + LINEAGE_COLUMNS if c not in raw.columns]
    return [
        CheckResult("raw: all 22 API columns + lineage columns present", "0 missing",
                    f"{len(missing)} missing {missing}" if missing else "0 missing", not missing),
        CheckResult("raw: row count", "> 0", str(len(raw)), len(raw) > 0),
    ]


def check_clean_frame(clean: pd.DataFrame) -> list[CheckResult]:
    """Checks on the cleaned rows that are about to be loaded."""
    results: list[CheckResult] = []
    n = len(clean)
    results.append(CheckResult("clean: row count", "> 0", str(n), n > 0))

    duplicates = int(clean["event_id"].duplicated().sum())
    results.append(CheckResult("clean: event_id unique", "0 duplicates", str(duplicates), duplicates == 0))

    for column in REQUIRED_COLUMNS:
        nulls = int(clean[column].isna().sum())
        results.append(CheckResult(f"clean: {column} not null", "0 nulls", str(nulls), nulls == 0))

    for column, (low, high) in [("latitude", LATITUDE_RANGE), ("longitude", LONGITUDE_RANGE),
                                ("magnitude", MAGNITUDE_RANGE), ("depth_km", DEPTH_RANGE_KM)]:
        values = clean[column].dropna()
        bad = int(((values < low) | (values > high)).sum())
        results.append(CheckResult(f"clean: {column} in range", f"{low} to {high}, 0 outside",
                                   f"{bad} outside", bad == 0))

    for column, flag in OPTIONAL_COLUMNS.items():
        nulls = int(clean[column].isna().sum() + clean[flag].isna().sum())
        results.append(CheckResult(f"clean: {column} and {flag} not null", "0 nulls",
                                   str(nulls), nulls == 0))
        negative = int((clean[column].dropna() < 0).sum())
        results.append(CheckResult(f"clean: {column} not negative", "0 negative", str(negative), negative == 0))
        reported = clean[flag].fillna(False).astype(bool)
        not_zero = int((~reported & (clean[column].fillna(0) != 0)).sum())
        results.append(CheckResult(f"clean: {column} is 0 when {flag} is false", "0 rows",
                                   str(not_zero), not_zero == 0))
        pct = 100.0 * int((~reported).sum()) / n if n else 0.0
        results.append(CheckResult(f"clean: {column} missing rate ({flag} = false)",
                                   f"<= {OPTIONAL_MISSING_MAX_PCT}%", f"{pct:.2f}%",
                                   pct <= OPTIONAL_MISSING_MAX_PCT))

    bad_status = int((~clean["status"].dropna().isin(ALLOWED_STATUS)).sum())
    results.append(CheckResult("clean: status is reviewed/automatic", "0 other values",
                               str(bad_status), bad_status == 0))

    now = pd.Timestamp(datetime.now(timezone.utc))
    times = clean["event_time"].dropna()
    bad_time = int(((times < EARLIEST_EVENT) | (times > now)).sum())
    results.append(CheckResult("clean: event_time not in the future or before 2000", "0 outside",
                               str(bad_time), bad_time == 0))

    updated = clean[["event_time", "usgs_updated_at"]].dropna()
    bad_order = int((updated["usgs_updated_at"] < updated["event_time"]).sum())
    results.append(CheckResult("clean: updated is not before the event", "0 rows",
                               str(bad_order), bad_order == 0))
    return results
