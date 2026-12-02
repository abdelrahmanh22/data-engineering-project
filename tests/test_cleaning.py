"""Tests for the Phase 3 cleaning rules and pre-load checks.

Run inside Docker (see README):
  docker compose run --rm -v ./tests:/app/tests --entrypoint python transform -m pytest tests -q
"""

import pandas as pd
import pytest

import cleaning
import quality


@pytest.mark.parametrize("place, lon, expected", [
    ("44 km S of Ugashik, Alaska", -157.0, ("United States", "country", "us_state")),
    ("10 km NE of Ridgecrest, CA", -117.0, ("United States", "country", "us_state")),
    ("5 km W of Tokyo, Japan", 139.0, ("Japan", "country", "after_comma")),
    ("Izu Islands, Japan region", 140.0, ("Japan", "country", "after_comma")),
    ("12 km S of Ensenada, B.C., MX", -116.0, ("Mexico", "country", "after_comma")),
    ("100 km W of Sittwe, Burma (Myanmar)", 92.0, ("Myanmar", "country", "after_comma")),
    ("8 km N of Menlo, Georgia", -85.4, ("United States", "country", "us_state")),
    ("12 km E of Oni, Georgia", 43.6, ("Georgia", "country", "after_comma")),
    ("2025 Kamchatka Peninsula, Russia Earthquake", 160.0, ("Russia", "country", "named_event+after_comma")),
    ("2025 Drake Passage Earthquake", -60.0, ("Drake Passage", "region", "named_event+no_comma_region")),
    ("Mid-Indian Ridge", 70.0, ("Mid-Indian Ridge", "region", "no_comma_region")),
    ("Southern Tibetan Plateau ", 85.0, ("Southern Tibetan Plateau", "region", "no_comma_region")),
    ("Burma", 95.0, ("Myanmar", "country", "no_comma_country")),
    ("5 km  N of  Oni,  Georgia ", 43.6, ("Georgia", "country", "after_comma")),
])
def test_extract_region(place, lon, expected):
    assert cleaning.extract_region(place, lon) == expected


def test_depth_class_boundaries():
    depth = pd.Series([-3.5, 0, 69.9, 70, 300, 300.1, 671])
    assert list(cleaning.depth_class(depth)) == [
        "shallow", "shallow", "shallow", "intermediate", "intermediate", "deep", "deep"]


def test_mag_band_boundaries():
    mag = pd.Series([2.5, 4.49, 4.5, 5.99, 6.0, 8.8])
    assert list(cleaning.mag_band(mag)) == [
        "M2.5-4.5", "M2.5-4.5", "M4.5-6.0", "M4.5-6.0", "M6.0+", "M6.0+"]


def raw_frame(rows):
    """Build a raw-like frame (all text) from a list of partial dicts."""
    base = {c: None for c in cleaning.RAW_COLUMNS}
    base.update({"time": "2025-07-29T23:24:52.483Z", "latitude": "52.5", "longitude": "160.3",
                 "depth": "35", "mag": "8.8", "magtype": "mww", "net": "us", "id": "us1",
                 "updated": "2025-08-01T00:00:00.000Z", "place": "x, Russia", "type": "earthquake",
                 "status": "reviewed", "magerror": "0.05", "deptherror": "1.8",
                 "horizontalerror": "6.1", "ingested_at": pd.Timestamp("2026-11-17", tz="UTC"),
                 "source_url": "u", "run_id": "r1"})
    return pd.DataFrame([{**base, **r} for r in rows])


def test_remove_duplicates_keeps_latest_updated():
    raw = raw_frame([
        {"id": "a", "updated": "2025-01-01T00:00:00.000Z", "mag": "4.0"},
        {"id": "a", "updated": "2025-03-01T00:00:00.000Z", "mag": "4.2"},
        {"id": "b"},
    ])
    kept, removed, _ = cleaning.rule_remove_duplicates(raw)
    assert removed == 1
    assert kept.set_index("id").loc["a", "mag"] == "4.2"


def test_keep_earthquakes_drops_other_types():
    raw = raw_frame([{"id": "a"}, {"id": "b", "type": "mining explosion"}, {"id": "c", "type": " Earthquake "}])
    kept, removed, _ = cleaning.rule_keep_earthquakes(raw)
    assert removed == 1
    assert sorted(kept["id"]) == ["a", "c"]


def test_cast_types_turns_bad_values_into_null():
    raw = raw_frame([{"latitude": "abc"}, {"latitude": "12.5"}])
    out, failed, _ = cleaning.rule_cast_types(raw)
    assert failed == 1
    assert out["latitude"].isna().tolist() == [True, False]


def test_missing_error_values_become_zero_with_false_flag():
    raw = raw_frame([{"id": "a"}, {"id": "b", "magerror": None, "horizontalerror": "bad"}])
    out, _, _ = cleaning.rule_cast_types(raw)
    out, filled, _ = cleaning.rule_missing_values(out)
    assert filled == 1
    out = out.set_index("id")
    assert out.loc["a", ["magerror", "has_mag_error"]].tolist() == [0.05, True]
    assert out.loc["b", ["magerror", "has_mag_error"]].tolist() == [0.0, False]
    assert out.loc["b", ["horizontalerror", "has_horizontal_error"]].tolist() == [0.0, False]
    assert out.loc["b", ["deptherror", "has_depth_error"]].tolist() == [1.8, True]
    assert not out[["magerror", "deptherror", "horizontalerror"]].isna().any().any()


def clean_frame_from(rows):
    df = raw_frame(rows)
    for _, func in cleaning.RULES:
        df, _, _ = func(df)
    return cleaning.to_clean_frame(df)


def failed_checks(clean):
    return [r.check_name for r in quality.check_clean_frame(clean) if not r.passed]


def test_pre_load_checks_pass_on_good_data():
    assert failed_checks(clean_frame_from([{"id": "a"}, {"id": "b", "mag": "4.6"}])) == []


def test_pre_load_checks_catch_latitude_200_and_negative_magnitude():
    failed = failed_checks(clean_frame_from([{"id": "a", "latitude": "200", "mag": "-1"}]))
    assert "clean: latitude in range" in failed
    assert "clean: magnitude in range" in failed


def test_pre_load_checks_catch_unreadable_required_value():
    failed = failed_checks(clean_frame_from([{"id": "a", "depth": "not-a-number"}]))
    assert "clean: depth_km not null" in failed


def test_pre_load_checks_catch_error_value_without_flag():
    clean = clean_frame_from([{"id": "a"}])
    clean.loc[0, "has_mag_error"] = False          # flag says "not reported" but the value is 0.05
    assert "clean: mag_error is 0 when has_mag_error is false" in failed_checks(clean)


def test_pre_load_checks_catch_too_many_unreported_errors():
    rows = [{"id": str(i), "magerror": None if i < 2 else "0.1"} for i in range(10)]   # 20% missing
    assert "clean: mag_error missing rate (has_mag_error = false)" in failed_checks(clean_frame_from(rows))
