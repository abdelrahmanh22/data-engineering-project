"""Calculations behind the dashboard: plain pandas, no Streamlit and no database, so they can be unit-tested.

The rules match the analytics views in sql/04_analytics_views.sql. Regional comparisons count
magnitude 4.5+ only: small earthquakes are over-reported where dense regional networks exist
(mostly the United States), so counting them would favour those places.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import pandas as pd

STRONG = 4.5          # M4.5+: recorded everywhere on Earth, so regions compare fairly
MAJOR = 6.0           # M6+: the "major" earthquakes
DEPTH_CLASSES = ["shallow", "intermediate", "deep"]     # < 70 km, 70-300 km, > 300 km
MAG_BANDS = ["M2.5-4.5", "M4.5-6.0", "M6.0+"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def filter_events(
    df: pd.DataFrame,
    years: Iterable[int] | None = None,
    magnitude: tuple[float, float] = (2.5, 10.0),
    regions: Iterable[str] | None = None,
    depth_classes: Iterable[str] | None = None,
) -> pd.DataFrame:
    """Keep the earthquakes that match the sidebar filters. An empty or None filter keeps everything."""
    mask = df["magnitude"].between(magnitude[0], magnitude[1])
    if years:
        mask &= df["year"].isin(list(years))
    if regions:
        mask &= df["region_name"].isin(list(regions))
    if depth_classes:
        mask &= df["depth_class"].isin(list(depth_classes))
    return df[mask]


def headline(df: pd.DataFrame) -> dict:
    """The numbers on the KPI cards. strong_change_pct compares M4.5+ counts of the first and last year."""
    if df.empty:
        return {"total": 0}
    strongest = df.loc[df["magnitude"].idxmax()]
    strong = df[df["magnitude"] >= STRONG]
    years = sorted(int(y) for y in df["year"].unique())
    change = None
    if len(years) >= 2:
        first = int((strong["year"] == years[0]).sum())
        last = int((strong["year"] == years[-1]).sum())
        change = 100.0 * (last - first) / first if first else None
    return {
        "total": len(df),
        "strong": len(strong),
        "major": int((df["magnitude"] >= MAJOR).sum()),
        "strongest_magnitude": float(strongest["magnitude"]),
        "strongest_place": str(strongest["place"]),
        "strongest_time": strongest["event_time"],
        "shallow_pct": 100.0 * float((df["depth_class"] == "shallow").mean()),
        "strong_change_pct": change,
        "first_year": years[0],
        "last_year": years[-1],
    }


def region_ranking(df: pd.DataFrame, min_magnitude: float = STRONG, top: int = 10) -> pd.DataFrame:
    """Regions ranked by number of earthquakes at or above min_magnitude (Question 1)."""
    sub = df[df["magnitude"] >= min_magnitude]
    if sub.empty:
        return pd.DataFrame(columns=["region_name", "quakes", "major", "max_magnitude"])
    out = (sub.groupby("region_name")
              .agg(quakes=("magnitude", "size"),
                   major=("magnitude", lambda s: int((s >= MAJOR).sum())),
                   max_magnitude=("magnitude", "max"))
              .reset_index()
              .sort_values(["quakes", "max_magnitude"], ascending=[False, False]))
    return out.head(top).reset_index(drop=True)


def depth_shares(df: pd.DataFrame, regions: list[str], band: str | None = None) -> pd.DataFrame:
    """Share of shallow / intermediate / deep earthquakes per region (Question 2).

    The first row is "Worldwide" (every earthquake in df). band limits the rows to one magnitude
    band; None keeps all magnitudes. Regions without any earthquake in the band are left out.
    Returns one row per region and depth class: region_name, depth_class, quakes, share_pct.
    """
    sub = df if band is None else df[df["mag_band"] == band]
    data = pd.concat([sub.assign(region_name="Worldwide"), sub[sub["region_name"].isin(regions)]])
    counts = (data.groupby(["region_name", "depth_class"]).size()
                  .unstack(fill_value=0)
                  .reindex(columns=DEPTH_CLASSES, fill_value=0))
    order = ["Worldwide"] + [r for r in regions if r in counts.index]
    counts = counts.loc[[r for r in order if r in counts.index]]
    counts = counts[counts.sum(axis=1) > 0]
    shares = counts.div(counts.sum(axis=1), axis=0) * 100.0
    out = (counts.stack().rename("quakes").to_frame()
                 .join(shares.stack().rename("share_pct"))
                 .reset_index())
    out["region_name"] = pd.Categorical(out["region_name"], categories=counts.index.tolist(), ordered=True)
    out["depth_class"] = pd.Categorical(out["depth_class"], categories=DEPTH_CLASSES, ordered=True)
    return out.sort_values(["region_name", "depth_class"]).reset_index(drop=True)


def monthly_counts(df: pd.DataFrame, region: str | None = None, min_magnitude: float = STRONG) -> pd.DataFrame:
    """Earthquakes per year and month (Question 3). Every month of every year in df is present (0 if none)."""
    years = sorted(int(y) for y in df["year"].unique())
    sub = df[df["magnitude"] >= min_magnitude]
    if region:
        sub = sub[sub["region_name"] == region]
    grid = pd.MultiIndex.from_product([years, range(1, 13)], names=["year", "month"])
    return (sub.groupby(["year", "month"]).size()
               .reindex(grid, fill_value=0)
               .rename("quakes")
               .reset_index())


def year_change(df: pd.DataFrame, min_magnitude: float = STRONG, top: int = 10) -> pd.DataFrame:
    """Regions whose M4.5+ count changed the most between the first and the last year in df.

    Columns: region_name, before, after, change (after - before). Ordered by the size of the
    change, largest first. Empty when df holds fewer than two years.
    """
    years = sorted(int(y) for y in df["year"].unique())
    if len(years) < 2:
        return pd.DataFrame(columns=["region_name", "before", "after", "change"])
    first, last = years[0], years[-1]
    sub = df[(df["magnitude"] >= min_magnitude) & df["year"].isin([first, last])]
    table = (sub.groupby(["region_name", "year"]).size()
                .unstack(fill_value=0)
                .reindex(columns=[first, last], fill_value=0))
    table.columns = ["before", "after"]
    table["change"] = table["after"] - table["before"]
    table["size"] = table["change"].abs()
    table = table.sort_values(["size", "change"], ascending=[False, False]).drop(columns="size")
    return table.head(top).reset_index()


def peak_month(monthly: pd.DataFrame) -> dict | None:
    """The busiest month in a monthly_counts table, with the same month one year earlier."""
    if monthly.empty or monthly["quakes"].max() == 0:
        return None
    row = monthly.loc[monthly["quakes"].idxmax()]
    year, month = int(row["year"]), int(row["month"])
    before = monthly[(monthly["year"] == year - 1) & (monthly["month"] == month)]["quakes"]
    return {"year": year, "month": month, "quakes": int(row["quakes"]),
            "year_before": int(before.iloc[0]) if len(before) else None}


def clean_place(place: str) -> str:
    """Short display name: "2025 Kamchatka Peninsula, Russia Earthquake" -> "Kamchatka Peninsula, Russia"."""
    text = re.sub(r"^\d{4}\s+", "", str(place).strip())
    text = re.sub(r"\s+Earthquake$", "", text)
    return text[:1].upper() + text[1:]


def strongest_events(df: pd.DataFrame, n: int = 10) -> pd.DataFrame:
    """The n strongest earthquakes, strongest first."""
    columns = ["magnitude", "place", "event_time", "depth_km", "region_name"]
    return df.nlargest(n, "magnitude")[columns].reset_index(drop=True)
