"""Tests for the dashboard calculations (dashboard/metrics.py).

Run inside the dashboard image (see README):
  docker compose run --rm --no-deps -v ./tests:/app/tests --entrypoint python dashboard -m pytest tests/test_dashboard_metrics.py -q
"""

import pandas as pd
import pytest

import metrics as m


def events(rows):
    """Build an events frame like analytics.vw_dashboard_events from (region, year, month, magnitude, depth_class)."""
    df = pd.DataFrame(rows, columns=["region_name", "year", "month", "magnitude", "depth_class"])
    df["event_id"] = [f"e{i}" for i in range(len(df))]
    df["place"] = df["region_name"]
    df["depth_km"] = df["depth_class"].map({"shallow": 10.0, "intermediate": 100.0, "deep": 500.0})
    df["mag_band"] = pd.cut(df["magnitude"], [0, 4.5, 6.0, 11], right=False, labels=m.MAG_BANDS).astype(str)
    df["event_time"] = pd.to_datetime(pd.DataFrame({"year": df["year"], "month": df["month"], "day": 1}), utc=True)
    return df


SAMPLE = events([
    ("Russia", 2024, 7, 4.6, "shallow"),
    ("Russia", 2025, 7, 8.8, "shallow"),
    ("Russia", 2025, 7, 5.0, "intermediate"),
    ("Russia", 2025, 8, 4.7, "shallow"),
    ("Japan", 2024, 1, 7.5, "shallow"),
    ("Japan", 2024, 2, 4.5, "deep"),
    ("United States", 2024, 3, 2.6, "shallow"),
    ("United States", 2024, 3, 2.9, "shallow"),
    ("United States", 2025, 4, 3.1, "shallow"),
    ("United States", 2025, 4, 3.3, "shallow"),
    ("United States", 2025, 4, 3.4, "shallow"),
])


def test_filter_events_combines_filters_and_empty_means_all():
    out = m.filter_events(SAMPLE, years=[2025], magnitude=(4.5, 10), regions=None, depth_classes=[])
    assert sorted(out["magnitude"]) == [4.7, 5.0, 8.8]
    assert len(m.filter_events(SAMPLE)) == len(SAMPLE)


def test_region_ranking_counts_only_strong_quakes():
    ranking = m.region_ranking(SAMPLE)
    assert ranking["region_name"].tolist() == ["Russia", "Japan"]          # United States has no M4.5+
    assert ranking.loc[0, "quakes"] == 4 and ranking.loc[0, "major"] == 1
    assert ranking.loc[1, "max_magnitude"] == 7.5


def test_region_ranking_with_small_quakes_shows_the_network_bias():
    assert m.region_ranking(SAMPLE, min_magnitude=2.5).loc[0, "region_name"] == "United States"


def test_depth_shares_add_up_to_100_and_start_with_worldwide():
    shares = m.depth_shares(SAMPLE, ["Japan", "Russia"])
    assert shares["region_name"].cat.categories.tolist() == ["Worldwide", "Japan", "Russia"]
    totals = shares.groupby("region_name", observed=True)["share_pct"].sum()
    assert totals.round(6).eq(100).all()
    japan = shares[shares["region_name"] == "Japan"].set_index("depth_class")["share_pct"]
    assert japan["shallow"] == pytest.approx(50) and japan["deep"] == pytest.approx(50)


def test_depth_shares_drop_regions_without_quakes_in_the_band():
    shares = m.depth_shares(SAMPLE, ["Japan", "Russia"], band="M6.0+")
    assert set(shares["region_name"].astype(str)) == {"Worldwide", "Japan", "Russia"}
    assert set(m.depth_shares(SAMPLE, ["United States"], band="M6.0+")["region_name"].astype(str)) == {"Worldwide"}


def test_monthly_counts_has_every_month_of_every_year():
    monthly = m.monthly_counts(SAMPLE, "Russia")
    assert len(monthly) == 24
    assert monthly.set_index(["year", "month"]).loc[(2025, 7), "quakes"] == 2
    assert monthly["quakes"].sum() == 4


def test_year_change_orders_by_size_of_change():
    change = m.year_change(SAMPLE)
    assert change["region_name"].tolist() == ["Russia", "Japan"]
    assert change.loc[0, ["before", "after", "change"]].tolist() == [1, 3, 2]
    assert change.loc[1, "change"] == -2
    assert m.year_change(SAMPLE[SAMPLE["year"] == 2025]).empty


def test_peak_month_and_same_month_a_year_earlier():
    peak = m.peak_month(m.monthly_counts(SAMPLE, "Russia"))
    assert peak == {"year": 2025, "month": 7, "quakes": 2, "year_before": 1}


@pytest.mark.parametrize("place, expected", [
    ("2025 Kamchatka Peninsula, Russia Earthquake", "Kamchatka Peninsula, Russia"),
    ("140 km E of Petropavlovsk-Kamchatsky, Russia", "140 km E of Petropavlovsk-Kamchatsky, Russia"),
    ("south of the Fiji Islands", "South of the Fiji Islands"),
])
def test_clean_place(place, expected):
    assert m.clean_place(place) == expected


def test_headline_numbers():
    k = m.headline(SAMPLE)
    assert (k["total"], k["strong"], k["major"]) == (11, 6, 2)
    assert k["strongest_magnitude"] == 8.8
    assert k["strong_change_pct"] == pytest.approx(0.0)    # 3 strong in 2024, 3 in 2025
