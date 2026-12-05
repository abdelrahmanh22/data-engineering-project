"""Global Earthquake Dashboard (Phase 5).

Answers the project's three questions (where, how deep, when) on the clean data the pipeline loads
into PostgreSQL. Start it with "docker compose up -d" and open http://localhost:8501.
The sidebar filters apply to every number and chart, except "Key findings" and "The data", which
always use all data. Every number on the page comes from the database; nothing is typed in by hand.
"""

from __future__ import annotations

from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

import charts
import data
import metrics as m

st.set_page_config(page_title="Global Earthquake Dashboard", page_icon="🌍", layout="wide",
                   initial_sidebar_state="expanded")
st.markdown(f"<style>{(Path(__file__).parent / 'style.css').read_text(encoding='utf-8')}</style>",
            unsafe_allow_html=True)

TRACE_SVG = (
    '<svg class="trace" viewBox="500 0 760 300" preserveAspectRatio="none" aria-hidden="true">'
    '<path d="M0 150 L520 150 L560 140 L590 168 L620 120 L650 186 L680 96 L705 214 L735 58 L760 252 '
    'L790 30 L815 276 L845 70 L870 226 L900 104 L930 194 L960 130 L990 168 L1020 140 L1060 156 L1100 146 '
    'L1160 152 L1920 150" fill="none" stroke="#D9532A" stroke-width="4" stroke-linejoin="round"/></svg>'
)


# ------------------------------------------------------------------ small HTML helpers
def html(block: str) -> None:
    st.markdown(block, unsafe_allow_html=True)


def section(tag: str, title: str, sub: str = "") -> None:
    sub_html = f'<p class="sub">{sub}</p>' if sub else ""
    html(f'<div class="sec"><p class="q">{tag}</p><h2>{title}</h2>{sub_html}</div>')


def finding(tag: str, big: str, text: str, color: str = "var(--magma)") -> str:
    return (f'<div class="find" style="--c:{color};"><p class="tag">{tag}</p>'
            f'<p class="big">{big}</p><p class="txt">{text}</p></div>')


def table(headers: list[str], rows: list[list[str]], numeric: set[int] = frozenset()) -> str:
    """A styled HTML table; columns whose index is in numeric are right-aligned."""
    head = "".join(f'<th class="{"num" if i in numeric else ""}">{h}</th>' for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(f'<td class="{"num" if i in numeric else ""}">{c}</td>'
                                    for i, c in enumerate(row)) + "</tr>" for row in rows)
    return f'<table class="tbl"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def when(ts) -> str:
    if ts is None or pd.isna(ts):
        return "unknown"
    return pd.Timestamp(ts).tz_convert("UTC").strftime("%d %b %Y · %H:%M UTC")


def label(region: str) -> str:
    return escape(region[:1].upper() + region[1:])


# ------------------------------------------------------------------ data
try:
    events = data.load_events()
    status = data.load_status()
except data.DatabaseUnavailable as exc:
    st.error(f"**The dashboard cannot read the data: {exc}.**  \n"
             "Start everything with `docker compose up -d`, then run `main_pipeline` once in Kestra "
             "(http://localhost:8080) and reload this page.")
    st.stop()

if events.empty:
    st.info("The database has no clean earthquakes yet. Run `main_pipeline` in Kestra (http://localhost:8080) "
            "and reload this page.")
    st.stop()

# ------------------------------------------------------------------ sidebar filters
with st.sidebar:
    html('<p class="side-title">Filters</p><p class="side-sub">Every number and chart follows these.</p>')
    year_options = [str(y) for y in sorted(events["year"].unique())]
    picked_years = st.segmented_control("Year", year_options, selection_mode="multi", default=year_options)
    magnitude_top = float(max(9.0, events["magnitude"].max()))
    magnitude = st.slider("Magnitude", 2.5, magnitude_top, (2.5, magnitude_top), step=0.1, format="M%.1f")
    depth_picked = st.pills("Depth", m.DEPTH_CLASSES, selection_mode="multi", default=m.DEPTH_CLASSES,
                            format_func=str.capitalize)
    region_options = events["region_name"].value_counts().index.tolist()
    regions = st.multiselect("Regions", region_options, placeholder="All regions",
                             format_func=lambda r: r[:1].upper() + r[1:])
    st.divider()
    if st.button("Reload data", icon=":material/refresh:", use_container_width=True,
                 help="Read the database again, e.g. after a Kestra run. Otherwise data is cached for 10 minutes."):
        data.clear_cache()
        st.rerun()
    html('<p class="side-foot">Source: USGS Earthquake Catalog (FDSN API), magnitude 2.5+.<br>'
         'Pipeline: Python → PostgreSQL → Kestra, refreshed daily at 02:00 UTC.</p>')

years = [int(y) for y in picked_years] if picked_years else None
df = m.filter_events(events, years=years, magnitude=magnitude, regions=regions, depth_classes=depth_picked or None)

# ------------------------------------------------------------------ hero
pre_ok, pre_total = status["pre_load"]
post_ok, post_total = status["post_load"]
checks_ok = pre_ok == pre_total and post_ok == post_total and pre_total > 0
dot = "var(--ok)" if checks_ok else "var(--magma)"
first_year, last_year = int(events["year"].min()), int(events["year"].max())
html(
    f'<div class="hero">{TRACE_SVG}'
    f'<p class="eyebrow">USGS EARTHQUAKE CATALOG · {first_year}–{last_year}</p>'
    f'<h1>Where, how deep and when the Earth shakes</h1>'
    f'<p class="lede">{len(events):,} earthquakes of magnitude 2.5 and above, collected, cleaned and checked '
    f'by our pipeline. Pick filters on the left: every number and chart below updates.</p>'
    f'<div class="chips">'
    f'<span class="chip"><span class="dot" style="background:{dot};"></span>'
    f'{pre_ok + post_ok} / {pre_total + post_total} quality checks passed</span>'
    f'<span class="chip">Data updated {when(status["last_ingestion"])}</span>'
    f'<span class="chip">Refreshed daily by Kestra</span>'
    f'</div></div>'
)

if df.empty:
    st.warning("No earthquakes match these filters. Widen the magnitude range or clear a filter.")
    st.stop()

# ------------------------------------------------------------------ KPI cards
k = m.headline(df)
year_text = f"{k['first_year']}–{k['last_year']}" if k["first_year"] != k["last_year"] else str(k["first_year"])
if k["strong_change_pct"] is not None:
    arrow, css = ("▲", "up") if k["strong_change_pct"] >= 0 else ("▼", "down")
    strong_note = (f'<span class="{css}">{arrow} {k["strong_change_pct"]:+.0f}%</span> '
                   f'in {k["last_year"]} vs {k["first_year"]}')
else:
    strong_note = "magnitude 4.5 and above"
cards = [
    ("var(--muted)", "Earthquakes", f"{k['total']:,}", f"M{magnitude[0]:.1f}–{magnitude[1]:.1f} · {year_text}"),
    ("var(--magma)", "Strong · M4.5+", f"{k['strong']:,}", strong_note),
    ("var(--amber)", "Major · M6+", f"{k['major']:,}", "magnitude 6 and above"),
    ("var(--magma)", "Strongest", f"M{k['strongest_magnitude']:.1f}",
     f"{escape(m.clean_place(k['strongest_place']))} · {k['strongest_time']:%d %b %Y}"),
    ("var(--sea)", "Shallow", f"{k['shallow_pct']:.0f}%", "of earthquakes start less than 70 km deep"),
]
html('<div class="kpis">' + "".join(
    f'<div class="kpi" style="--accent:{c};"><p class="label">{label_}</p><p class="value">{value}</p>'
    f'<p class="meta">{note}</p></div>' for c, label_, value, note in cards) + "</div>")

tab_overview, tab_where, tab_deep, tab_when, tab_data = st.tabs(["Overview", "Where", "How deep", "When", "The data"])

# ------------------------------------------------------------------ Overview
with tab_overview:
    head, toggle_col = st.columns([3, 1], vertical_alignment="bottom")
    with head:
        section("THE MAP", "Every earthquake, by depth and strength",
                "Centred on the Pacific · colour = depth · size = magnitude · stars = the five strongest. "
                "Hover over a point for details.")
    with toggle_col:
        only_strong = st.toggle("Strong earthquakes only (M4.5+)", value=True,
                                help="Tens of thousands of small points slow the map down. "
                                     "M4.5+ are the ones felt widely and recorded everywhere on Earth.")
    points = df[df["magnitude"] >= m.STRONG] if only_strong else df
    if points.empty:
        st.info("No M4.5+ earthquakes match the filters. Switch the toggle off to see all of them.")
    else:
        st.plotly_chart(charts.world_map(points, df, zoom=bool(regions)), use_container_width=True,
                        config=charts.CONFIG)

    section("KEY FINDINGS", "What the data says", "On all data, whatever the filters.")
    col_where, col_deep, col_when = st.columns(3, gap="medium")
    # Where: the region with the most strong earthquakes.
    ranking_all = m.region_ranking(events, top=2)
    lead, second = ranking_all.iloc[0], ranking_all.iloc[1]
    with col_where:
        html(finding("Q1 · WHERE", label(lead["region_name"]),
                     f"<b>{lead['quakes']:,}</b> strong earthquakes (M4.5+), the most of any region. "
                     f"{label(second['region_name'])} is second with {second['quakes']:,}."))
    # How deep: worldwide shallow share vs the top region where earthquakes start deepest.
    top_regions = m.region_ranking(events, top=10)["region_name"].tolist()
    mix = m.depth_shares(events, top_regions, band="M4.5-6.0")
    shallow = mix[(mix["depth_class"] == "shallow") & (mix["region_name"] != "Worldwide")]
    deepest = shallow.loc[shallow["share_pct"].idxmin()]
    world_shallow = 100.0 * float((events["depth_class"] == "shallow").mean())
    with col_deep:
        html(finding("Q2 · HOW DEEP", f"{world_shallow:.0f}% shallow",
                     f"Most earthquakes start less than 70 km down. In <b>{label(str(deepest['region_name']))}</b> "
                     f"only <b>{deepest['share_pct']:.0f}%</b> do (M4.5–6.0): there, many start deep inside the "
                     f"mantle, where one plate sinks under another.", "var(--amber)"))
    # When: the region whose activity changed most, its busiest month and what started it.
    change_all = m.year_change(events, top=1)
    with col_when:
        if not change_all.empty:
            mover = change_all.iloc[0]["region_name"]
            peak = m.peak_month(m.monthly_counts(events, mover))
            in_month = events[(events["region_name"] == mover) & (events["year"] == peak["year"])
                              & (events["month"] == peak["month"])]
            trigger = in_month.loc[in_month["magnitude"].idxmax()]
            before = f", against {peak['year_before']} a year earlier" if peak["year_before"] is not None else ""
            html(finding("Q3 · WHEN", f"{peak['quakes']:,} in {m.MONTHS[peak['month'] - 1]} {peak['year']}",
                         f"Strong earthquakes in <b>{label(mover)}</b> in one month{before}. It began with the "
                         f"<b>M{trigger['magnitude']:.1f}</b> earthquake of {trigger['event_time']:%d %b %Y} and "
                         f"the aftershocks that followed.", "var(--sea)"))

# ------------------------------------------------------------------ Q1 Where
with tab_where:
    section("Q1 · WHERE", "Which regions have the most strong earthquakes?",
            "Earthquakes of magnitude 4.5 and above per region, with your filters applied.")
    left, right = st.columns([1.6, 1], gap="large")
    with left:
        all_magnitudes = st.toggle("Count small earthquakes too (M2.5+)", value=False,
                                   help="Shows why we compare regions at M4.5+ only.")
        min_mag = float(df["magnitude"].min()) if all_magnitudes else m.STRONG
        ranking = m.region_ranking(df, min_magnitude=min_mag, top=12)
        if ranking.empty:
            st.info("No earthquakes of M4.5+ match the filters.")
        else:
            st.plotly_chart(charts.region_bars(ranking), use_container_width=True, config=charts.CONFIG)
    with right:
        strong_ranking = m.region_ranking(df, top=50)
        if all_magnitudes and len(ranking) and len(strong_ranking) \
                and strong_ranking.iloc[0]["region_name"] != ranking.iloc[0]["region_name"]:
            html(f'<div class="note warm">Counting small earthquakes, <b>{label(ranking.iloc[0]["region_name"])}</b> '
                 f'jumps to first place with {ranking.iloc[0]["quakes"]:,}. Its dense local networks record tiny '
                 f'earthquakes that go unrecorded elsewhere, so this ranking measures sensors, not earthquakes. '
                 f'That is why we compare regions at M4.5+.</div>')
        else:
            html('<div class="note"><b>Why only M4.5+?</b> Small earthquakes are only recorded where many '
                 'sensors stand close together, mostly in the United States. From magnitude 4.5, networks '
                 'everywhere on Earth record them, so regions can be compared fairly. Switch on the toggle '
                 'to see the difference.</div>')
        if len(strong_ranking):
            most_major = strong_ranking.sort_values(["major", "quakes"], ascending=False).iloc[0]
            html(finding("MOST MAJOR EARTHQUAKES", f"{int(most_major['major'])} × M6+",
                         f"in <b>{label(most_major['region_name'])}</b>, the most of any region with your filters.",
                         "var(--amber)"))
            strongest = df.loc[df["magnitude"].idxmax()]
            html(finding("STRONGEST", f"M{strongest['magnitude']:.1f}",
                         f"{escape(m.clean_place(strongest['place']))}, {strongest['event_time']:%d %b %Y}, "
                         f"{strongest['depth_km']:.0f} km deep."))

    section("STRONGEST", "The 10 strongest earthquakes", "With your filters applied.")
    top10 = m.strongest_events(df, 10)
    html(table(["#", "Magnitude", "Where", "Region", "Date", "Depth"],
               [[str(i + 1), f'<span class="mag">M{r.magnitude:.1f}</span>', escape(m.clean_place(r.place)),
                 label(r.region_name), f"{r.event_time:%d %b %Y}", f"{r.depth_km:.0f} km"]
                for i, r in enumerate(top10.itertuples())], numeric={5}))

# ------------------------------------------------------------------ Q2 How deep
with tab_deep:
    section("Q2 · HOW DEEP", "Shallow, intermediate or deep?",
            "Shallow &lt; 70 km · intermediate 70–300 km · deep &gt; 300 km. Shallow earthquakes shake the "
            "surface hardest; deep ones are felt over a wider area but more weakly.")
    band_choice = st.segmented_control("Magnitude band", ["All", *m.MAG_BANDS], default="M4.5-6.0",
                                       help="Compare regions within one band: strong and weak earthquakes "
                                            "have different depth patterns.")
    band = None if band_choice in (None, "All") else band_choice
    depth_regions = regions or m.region_ranking(df, top=10)["region_name"].tolist()
    left, right = st.columns([1.25, 1], gap="large")
    with left:
        shares = m.depth_shares(df, depth_regions, band=band)
        if shares.empty:
            st.info("No earthquakes in this magnitude band match the filters.")
        else:
            st.plotly_chart(charts.depth_stack(shares), use_container_width=True, config=charts.CONFIG)
            html('<p class="side-foot">Regions: the 10 with the most M4.5+ earthquakes, or the ones you picked '
                 'in the sidebar. The first bar is every earthquake that matches the filters.</p>')
    with right:
        st.plotly_chart(charts.depth_histogram(df), use_container_width=True, config=charts.CONFIG)
        deep = df[df["depth_class"] == "deep"]
        if len(deep):
            deep_region = deep["region_name"].value_counts()
            html(f'<div class="note"><b>{len(deep):,} deep earthquakes</b> ({100 * len(deep) / len(df):.1f}% of '
                 f'all). The region with the most: <b>{label(deep_region.index[0])}</b> ({deep_region.iloc[0]:,}). '
                 f'They happen inside plates that sink hundreds of kilometres into the mantle: the second '
                 f'hump on the right of the chart.</div>')

# ------------------------------------------------------------------ Q3 When
with tab_when:
    present_years = sorted(df["year"].unique())
    span = f"{present_years[0]} to {present_years[-1]}" if len(present_years) > 1 else str(present_years[0])
    section("Q3 · WHEN", f"How did activity change from {span}?",
            "Strong earthquakes (M4.5+) per month worldwide. Spikes are usually one large earthquake and its "
            "aftershocks.")
    st.plotly_chart(charts.monthly_lines(m.monthly_counts(df)), use_container_width=True, config=charts.CONFIG)

    change = m.year_change(df, top=10)
    left, right = st.columns([1.3, 1], gap="large")
    with left:
        strong_regions = df.loc[df["magnitude"] >= m.STRONG, "region_name"].value_counts().index.tolist()
        section("ONE REGION", "Month by month")
        if not strong_regions:
            st.info("No M4.5+ earthquakes match the filters.")
        else:
            default_region = change.iloc[0]["region_name"] if len(change) else strong_regions[0]
            region = st.selectbox("Region", strong_regions, format_func=lambda r: r[:1].upper() + r[1:],
                                  index=strong_regions.index(default_region) if default_region in strong_regions else 0)
            monthly = m.monthly_counts(df, region)
            st.plotly_chart(charts.monthly_bars(monthly), use_container_width=True, config=charts.CONFIG)
            peak = m.peak_month(monthly)
            if peak:
                before = (f", against <b>{peak['year_before']:,}</b> in {m.MONTHS[peak['month'] - 1]} "
                          f"{peak['year'] - 1}" if peak["year_before"] is not None else "")
                html(f'<div class="note warm">Busiest month in {label(region)}: <b>{m.MONTHS[peak["month"] - 1]} '
                     f'{peak["year"]}</b> with <b>{peak["quakes"]:,}</b> strong earthquakes{before}.</div>')
    with right:
        if change.empty:
            st.info("Pick two years in the sidebar to compare them.")
        else:
            section("CHANGE", f"Biggest changes, {present_years[0]} → {present_years[-1]}",
                    "Difference in M4.5+ earthquakes per region.")
            st.plotly_chart(charts.change_bars(change, present_years[0], present_years[-1]),
                            use_container_width=True, config=charts.CONFIG)

# ------------------------------------------------------------------ The data
with tab_data:
    section("THE DATA", "From the USGS API to this page",
            "What the pipeline did to the data before any chart was drawn. Always on all data.")
    cleaning = status["cleaning"]
    removed = cleaning.loc[cleaning["rule"].str.contains("earthquake", case=False), "rows_affected"]
    removed_text = f"−{int(removed.iloc[0]):,} non-earthquakes" if len(removed) else "7 cleaning rules"
    steps = [
        ("", "Source", "USGS API", "2 years, requested month by month"),
        ("", "Raw layer", f"{status['raw_rows']:,}", "events stored exactly as received"),
        ("", "Cleaning", "7 rules", removed_text),
        ("hot", "Clean data", f"{len(events):,}", "earthquakes in the star schema"),
        ("", "Quality", f"{pre_ok + post_ok}/{pre_total + post_total}", "checks passed on the last run"),
        ("", "Dashboard", "Live", "read-only, refreshed after each run"),
    ]
    html('<div class="flow">' + '<span class="arrow">→</span>'.join(
        f'<div class="step {cls}"><p class="k">{k_}</p><p class="v">{v}</p><p class="d">{d}</p></div>'
        for cls, k_, v, d in steps) + "</div>")

    left, right = st.columns([1.45, 1], gap="large")
    with left:
        section("CLEANING", "What each rule did on the last run")
        html(table(["#", "Rule", "Rows before", "Rows after", "Rows affected"],
                   [[str(r.step), escape(r.rule[:1].upper() + r.rule[1:]), f"{r.rows_before:,}",
                     f"{r.rows_after:,}", f"{r.rows_affected:,}"] for r in cleaning.itertuples()],
                   numeric={2, 3, 4}))
    with right:
        section("MISSING VALUES", "Measurement errors USGS did not report")
        names = {"mag_error": "Magnitude error", "depth_error": "Depth error", "horizontal_error": "Location error"}
        rows = "".join(
            f'<div class="bar-row"><div class="lab">{names[col]}<span>{pct:.2f}% not reported</span></div>'
            f'<div class="track"><div class="fill" style="width:{min(pct * 10, 100):.1f}%;"></div></div></div>'
            for col, pct in status["missing_pct"].items())
        html(rows + '<div class="note">No empty cells in the clean data: an unreported value is stored as '
                    '<b>0</b> with a <b>true/false flag</b> (false = not reported), so a filler is never '
                    'mistaken for a real measurement. Bars are scaled to 10%, the most the checks allow.</div>')
        html(finding("CHECKS", f"{pre_ok}/{pre_total} · {post_ok}/{post_total}",
                     f"Checks before loading · checks after loading, last run {when(status['last_checks'])}. "
                     "If one fails, nothing bad reaches these charts.", "var(--ok)"))
