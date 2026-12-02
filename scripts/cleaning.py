"""Phase 3 cleaning rules: raw text rows -> clean, typed earthquake rows.

Every rule is a small function that takes a DataFrame and returns the new DataFrame plus how
many rows it affected, so the transform script can log before/after counts for each rule.
Nothing here touches the database; the raw layer is only read.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

RAW_COLUMNS = [
    "time", "latitude", "longitude", "depth", "mag", "magtype", "nst", "gap", "dmin", "rms",
    "net", "id", "updated", "place", "type", "horizontalerror", "deptherror", "magerror",
    "magnst", "status", "locationsource", "magsource",
]
LINEAGE_COLUMNS = ["ingested_at", "source_url", "run_id"]

TEXT_COLUMNS = ["place", "magtype", "net", "type", "status", "id"]
NUMERIC_COLUMNS = ["latitude", "longitude", "depth", "mag", "horizontalerror", "deptherror", "magerror"]
TIMESTAMP_COLUMNS = ["time", "updated"]

# ------------------------------------------------------------------ region rules

US_STATES = {
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut",
    "Delaware", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa",
    "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan",
    "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire",
    "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio",
    "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota",
    "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington", "West Virginia",
    "Wisconsin", "Wyoming", "District of Columbia",
}
US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
    "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC",
}
# Different spellings of the same country after the last comma.
COUNTRY_ALIASES = {
    "MX": "Mexico",
    "Burma (Myanmar)": "Myanmar",
    "Burma": "Myanmar",
    "Federated States of Micronesia": "Micronesia",
}
# Places with no comma that still name a single country.
NO_COMMA_COUNTRIES = {
    "Burma": "Myanmar",
    "Burma (Myanmar)": "Myanmar",
    "Southern Alaska": "United States",
    "South Australia": "Australia",
}
NAMED_EVENT = re.compile(r"^\d{4} (?P<inner>.+) Earthquake$")


def normalize_spaces(text: str) -> str:
    """Trim the ends and turn repeated spaces into one ("Southern Tibetan Plateau " -> ...)."""
    return re.sub(r"\s+", " ", text).strip()


def extract_region(place: str, longitude: float) -> tuple[str, str, str]:
    """Return (region_name, region_type, rule) for one USGS place text.

    Rules, in order:
      named_event   "2025 Kamchatka Peninsula, Russia Earthquake" -> look inside the name
      us_state      "..., Alaska" / "..., CA"  -> United States
      after_comma   "44 km S of Ugashik, Japan" -> Japan  ("Japan region" -> Japan)
      no_comma      "Mid-Indian Ridge" -> kept as a region (sea, ridge or remote area)
    "Georgia" is the only name used both by a US state and a country: a western longitude
    means the US state.
    """
    text = normalize_spaces(place)
    rule_prefix = ""
    match = NAMED_EVENT.match(text)
    if match:
        text = match.group("inner")
        rule_prefix = "named_event+"

    if "," not in text:
        if text in NO_COMMA_COUNTRIES:
            return NO_COMMA_COUNTRIES[text], "country", rule_prefix + "no_comma_country"
        return text, "region", rule_prefix + "no_comma_region"

    name = text.rsplit(",", 1)[1].strip()
    if name.endswith(" region"):
        name = name[: -len(" region")]
    if name == "Georgia":
        if longitude < 0:
            return "United States", "country", rule_prefix + "us_state"
        return "Georgia", "country", rule_prefix + "after_comma"
    if name in US_STATES or name in US_STATE_CODES:
        return "United States", "country", rule_prefix + "us_state"
    return COUNTRY_ALIASES.get(name, name), "country", rule_prefix + "after_comma"


# ------------------------------------------------------------------ derived columns

def depth_class(depth_km: pd.Series) -> pd.Series:
    """shallow: < 70 km, intermediate: 70-300 km, deep: > 300 km (standard seismology bands)."""
    return pd.Series(
        np.select([depth_km < 70, depth_km <= 300], ["shallow", "intermediate"], default="deep"),
        index=depth_km.index,
    )


def mag_band(magnitude: pd.Series) -> pd.Series:
    """M2.5-4.5: below 4.5, M4.5-6.0: 4.5 up to below 6.0, M6.0+: 6.0 and above.

    The 4.5 and 6.0 cut-offs are the ones our analytical questions use.
    """
    return pd.Series(
        np.select([magnitude < 4.5, magnitude < 6.0], ["M2.5-4.5", "M4.5-6.0"], default="M6.0+"),
        index=magnitude.index,
    )


# ------------------------------------------------------------------ rules
# Each rule returns (new_df, rows_affected, note).

def rule_remove_duplicates(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Keep one row per id: the version with the latest `updated`, then the latest load.

    The raw table is append-only, so every ingestion run adds a copy of each event.
    """
    updated = pd.to_datetime(df["updated"], utc=True, errors="coerce")
    ordered = df.assign(_updated=updated).sort_values(
        ["id", "_updated", "ingested_at"], ascending=[True, False, False], na_position="last"
    )
    kept = ordered.drop_duplicates(subset="id", keep="first").drop(columns="_updated")
    return kept, len(df) - len(kept), "kept the latest version of each event id"


def rule_keep_earthquakes(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Keep only type = earthquake. Other events (explosions, ice quakes...) stay in raw only."""
    event_type = df["type"].fillna("").str.strip().str.lower()
    removed = df.loc[event_type != "earthquake", "type"].value_counts().to_dict()
    kept = df[event_type == "earthquake"]
    return kept, len(df) - len(kept), f"removed types: {removed}" if removed else "nothing removed"


def rule_fix_text(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Trim spaces and collapse double spaces in text; lower-case the code columns."""
    out = df.copy()
    changed = pd.Series(False, index=out.index)
    lower_case = {"magtype", "net", "type", "status"}
    for column in TEXT_COLUMNS:
        original = out[column]

        def fix(value, lower=column in lower_case):
            if not isinstance(value, str):
                return value
            value = normalize_spaces(value)
            return value.lower() if lower else value

        fixed = original.map(fix)
        changed |= fixed.fillna("") != original.fillna("")
        out[column] = fixed
    return out, int(changed.sum()), "rows with at least one text value fixed"


def rule_cast_types(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Text -> UTC timestamps and numbers. A value that cannot be converted becomes NULL.

    Such a NULL in a required column is then caught by the pre-load checks, which stop the
    pipeline: we never invent or silently drop an impossible value.
    """
    out = df.copy()
    failed = 0
    for column in TIMESTAMP_COLUMNS:
        converted = pd.to_datetime(out[column], utc=True, errors="coerce", format="ISO8601")
        failed += int((out[column].notna() & converted.isna()).sum())
        out[column] = converted
    for column in NUMERIC_COLUMNS:
        converted = pd.to_numeric(out[column], errors="coerce")
        failed += int((out[column].notna() & converted.isna()).sum())
        out[column] = converted
    return out, failed, "values that could not be converted (set to NULL)"


# Optional measurement-error columns (raw name -> flag column that says USGS reported it).
ERROR_FLAGS = {
    "magerror": "has_mag_error",
    "deptherror": "has_depth_error",
    "horizontalerror": "has_horizontal_error",
}


def rule_missing_values(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Optional measurement-error columns: no NULLs, a 0 plus a true/false flag instead.

    For each error column a flag column is added first: true when USGS reported the value,
    false when it did not. Then the missing value is filled with 0. The flag is what keeps
    the 0 honest: a 0 with flag false means "not reported", not "no error", so any analysis
    of the error columns must filter on the flag first.
    Required columns are never filled: a missing required value stops the pipeline in the
    pre-load checks.
    """
    out = df.copy()
    for column, flag in ERROR_FLAGS.items():
        out[flag] = out[column].notna()
        out[column] = out[column].fillna(0.0)
    rows_filled = int((~out[list(ERROR_FLAGS.values())]).any(axis=1).sum())
    return out, rows_filled, "rows with a missing optional error value: filled with 0, flag set to false"


def rule_add_region(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Extract region_name and region_type from place (see extract_region)."""
    out = df.copy()
    results = [
        extract_region(place, lon) if isinstance(place, str) else (None, None, "missing_place")
        for place, lon in zip(out["place"], out["longitude"])
    ]
    out["region_name"] = [r[0] for r in results]
    out["region_type"] = [r[1] for r in results]
    rule_counts = pd.Series([r[2] for r in results]).value_counts().to_dict()
    return out, len(out), f"rows per rule: {rule_counts}"


def rule_add_classes(df: pd.DataFrame) -> tuple[pd.DataFrame, int, str]:
    """Add depth_class and mag_band from the numeric values."""
    out = df.copy()
    out["depth_class"] = depth_class(out["depth"])
    out["mag_band"] = mag_band(out["mag"])
    counts = out["depth_class"].value_counts().to_dict() | out["mag_band"].value_counts().to_dict()
    return out, len(out), f"{counts}"


RULES = [
    ("remove duplicate event ids (keep latest version)", rule_remove_duplicates),
    ("keep only type = earthquake", rule_keep_earthquakes),
    ("fix text formatting (spaces, lower-case codes)", rule_fix_text),
    ("cast text to timestamps and numbers", rule_cast_types),
    ("handle missing values (optional columns: 0 + has_* flag)", rule_missing_values),
    ("extract region from place", rule_add_region),
    ("add depth_class and mag_band", rule_add_classes),
]


def to_clean_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Rename and select the final columns of the fact table (before keys are added)."""
    return pd.DataFrame({
        "event_id": df["id"],
        "event_time": df["time"],
        "latitude": df["latitude"],
        "longitude": df["longitude"],
        "depth_km": df["depth"],
        "magnitude": df["mag"],
        "mag_type": df["magtype"],
        "network": df["net"],
        "status": df["status"],
        "place": df["place"],
        "region_name": df["region_name"],
        "region_type": df["region_type"],
        "depth_class": df["depth_class"],
        "mag_band": df["mag_band"],
        "mag_error": df["magerror"],
        "depth_error": df["deptherror"],
        "horizontal_error": df["horizontalerror"],
        "has_mag_error": df["has_mag_error"],
        "has_depth_error": df["has_depth_error"],
        "has_horizontal_error": df["has_horizontal_error"],
        "usgs_updated_at": df["updated"],
    }).reset_index(drop=True)
