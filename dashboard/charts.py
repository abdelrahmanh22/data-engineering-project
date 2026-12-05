"""Plotly figures for the dashboard, all in one visual style.

Colours match the project presentation: magma for shallow earthquakes and highlights, amber for
intermediate, sea blue for deep; grey for the earlier year in year-to-year comparisons.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from metrics import DEPTH_CLASSES, MONTHS, clean_place

# ------------------------------------------------------------------ palette
BG_CARD = "#1A222D"
LINE = "#2A3442"
TEXT = "#F3F0EA"
MUTED = "#9AA8B8"
MAGMA = "#D9532A"
AMBER = "#F2A541"
SEA = "#2B7FA8"
SLATE = "#46566A"
GREY = "#6B7A8C"
DEPTH_COLORS = {"shallow": MAGMA, "intermediate": AMBER, "deep": SEA}
DEPTH_LABELS = {"shallow": "Shallow  < 70 km", "intermediate": "Intermediate  70–300 km", "deep": "Deep  > 300 km"}
FONT = "Inter, 'Segoe UI', Arial, sans-serif"

# Passed to st.plotly_chart: no toolbar, no scroll-zoom that would steal the page scroll.
# topojsonURL: the world map outline ships in static/ (served at /app/static/), so the map works offline.
CONFIG = {"displayModeBar": False, "scrollZoom": False, "responsive": True, "topojsonURL": "/app/static/"}


def _style(fig: go.Figure, height: int) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=8, t=40, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=FONT, size=14, color=TEXT),
        hoverlabel=dict(bgcolor=BG_CARD, bordercolor=LINE, font=dict(family=FONT, size=14, color=TEXT)),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="left", x=0, traceorder="normal",
                    bgcolor="rgba(0,0,0,0)", font=dict(color=MUTED, size=13)),
        barcornerradius=5,
    )
    for axis in (fig.update_xaxes, fig.update_yaxes):
        axis(gridcolor=LINE, zerolinecolor=LINE, linecolor=LINE,
             tickfont=dict(color=MUTED), title_font=dict(color=MUTED, size=13))
    return fig


def _label(text: str) -> str:
    """Region names from USGS can start lower-case ("south of the Fiji Islands")."""
    return text[:1].upper() + text[1:]


def _marker_size(magnitude: pd.Series) -> np.ndarray:
    """Marker size grows faster than magnitude, as the energy does: M4.5 ≈ 7 px, M6 ≈ 12 px, M8.8 ≈ 28 px."""
    return 3.5 + np.clip(magnitude.to_numpy() - 2.5, 0, None) ** 1.7 * 1.08


def _hover(df: pd.DataFrame) -> list[str]:
    return [f"<b>M{m:.1f}</b> · {clean_place(p)}<br>Depth {d:.0f} km · {t:%d %b %Y}"
            for m, p, d, t in zip(df["magnitude"], df["place"], df["depth_km"], df["event_time"])]


# ------------------------------------------------------------------ overview
def world_map(points: pd.DataFrame, highlight_from: pd.DataFrame, stars: int = 5, zoom: bool = False) -> go.Figure:
    """Earthquakes on a world map centred on the Pacific: colour = depth class, size = magnitude, stars = strongest.

    zoom=True fits the map to the points (used when regions are picked in the sidebar).
    """
    fig = go.Figure()
    for depth in DEPTH_CLASSES:
        sub = points[points["depth_class"] == depth]
        fig.add_trace(go.Scattergeo(
            lon=sub["longitude"], lat=sub["latitude"], mode="markers", name=DEPTH_LABELS[depth],
            marker=dict(size=_marker_size(sub["magnitude"]), color=DEPTH_COLORS[depth], opacity=0.5,
                        line=dict(width=0)),
            hovertext=_hover(sub), hovertemplate="%{hovertext}<extra></extra>",
        ))
    top = highlight_from.nlargest(stars, "magnitude")
    labels, placed = [], []                 # label a star only if no stronger star is within 3 degrees
    for lon, lat, mag in zip(top["longitude"], top["latitude"], top["magnitude"]):
        near = any(abs(lon - x) < 3 and abs(lat - y) < 3 for x, y in placed)
        labels.append("" if near else f"<b>M{mag:.1f}</b>")
        placed.append((lon, lat))
    fig.add_trace(go.Scattergeo(
        lon=top["longitude"], lat=top["latitude"], mode="markers+text", name=f"The {stars} strongest",
        marker=dict(size=18, symbol="star", color="#FFFFFF", line=dict(width=1.5, color=MAGMA)),
        text=labels,
        textposition=["middle right" if i % 2 == 0 else "middle left" for i in range(len(top))],
        textfont=dict(color=TEXT, size=13, family=FONT),
        hovertext=_hover(top), hovertemplate="%{hovertext}<extra></extra>",
    ))
    fig.update_geos(
        projection_type="natural earth", projection_rotation=dict(lon=165),   # Pacific in the middle
        showframe=False, bgcolor="rgba(0,0,0,0)",
        showland=True, landcolor="#202A36", showocean=True, oceancolor="#0C1117",
        showcountries=True, countrycolor="#2F3B4A", countrywidth=0.5,
        showcoastlines=True, coastlinecolor="#3A4757", coastlinewidth=0.6, showlakes=False,
    )
    if zoom:
        fig.update_geos(fitbounds="locations")
    else:
        fig.update_geos(lataxis_range=[-66, 84])
    _style(fig, 620)
    fig.update_layout(margin=dict(l=0, r=0, t=0, b=0),
                      legend=dict(orientation="h", yanchor="top", y=0.0, xanchor="center", x=0.5,
                                  itemsizing="constant", font=dict(size=14)))
    return fig


# ------------------------------------------------------------------ Q1 where
def region_bars(ranking: pd.DataFrame) -> go.Figure:
    """Horizontal bars, the leader in magma, the rest in slate."""
    colors = [MAGMA] + [SLATE] * (len(ranking) - 1)
    fig = go.Figure(go.Bar(
        x=ranking["quakes"], y=[_label(r) for r in ranking["region_name"]], orientation="h",
        marker=dict(color=colors), text=[f"{v:,}" for v in ranking["quakes"]],
        textposition="outside", textfont=dict(color=TEXT, size=15), cliponaxis=False,
        customdata=np.stack([ranking["major"], ranking["max_magnitude"]], axis=-1),
        hovertemplate="<b>%{y}</b><br>%{x:,} earthquakes<br>%{customdata[0]} of them M6+"
                      "<br>strongest M%{customdata[1]:.1f}<extra></extra>",
    ))
    _style(fig, 44 * len(ranking) + 40)
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=TEXT, size=15), ticksuffix="  ")
    fig.update_xaxes(visible=False, range=[0, ranking["quakes"].max() * 1.14 if len(ranking) else 1])
    fig.update_layout(margin=dict(l=8, r=8, t=4, b=4), bargap=0.3)
    return fig


# ------------------------------------------------------------------ Q2 how deep
def depth_stack(shares: pd.DataFrame) -> go.Figure:
    """100 % stacked bars: the depth mix of each region, Worldwide first."""
    fig = go.Figure()
    present = set(shares["region_name"])
    regions = [r for r in shares["region_name"].cat.categories if r in present]
    for depth in DEPTH_CLASSES:
        sub = shares[shares["depth_class"] == depth].set_index("region_name").reindex(regions)
        values = sub["share_pct"].fillna(0)
        fig.add_trace(go.Bar(
            x=values, y=[_label(r) for r in regions], orientation="h", name=depth.capitalize(),
            marker=dict(color=DEPTH_COLORS[depth]),
            text=[f"{v:.0f}%" if v >= 8 else "" for v in values], textangle=0,
            textposition="inside", insidetextanchor="middle",
            textfont=dict(color="#151B24" if depth == "intermediate" else TEXT, size=13),
            customdata=sub["quakes"].fillna(0).astype(int),
            hovertemplate=f"<b>%{{y}}</b><br>{depth}: %{{x:.1f}}% (%{{customdata:,}} earthquakes)<extra></extra>",
        ))
    _style(fig, 42 * len(regions) + 80)
    fig.update_layout(barmode="stack", bargap=0.28, barcornerradius=0, margin=dict(l=8, r=8, t=36, b=8))
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=TEXT, size=15), ticksuffix="  ")
    fig.update_xaxes(range=[0, 100], ticksuffix="%", showgrid=False)
    return fig


def depth_histogram(df: pd.DataFrame) -> go.Figure:
    """How deep earthquakes are, in 10 km steps, coloured by depth class, on a log scale so rare deep ones show."""
    fig = go.Figure()
    for depth in DEPTH_CLASSES:
        sub = df[df["depth_class"] == depth]
        fig.add_trace(go.Histogram(
            x=sub["depth_km"], xbins=dict(start=-10, end=710, size=10), name=depth.capitalize(),
            marker=dict(color=DEPTH_COLORS[depth]),
            hovertemplate="%{x} km: %{y:,} earthquakes<extra></extra>",
        ))
    _style(fig, 400)
    fig.update_layout(barmode="overlay", bargap=0.08, barcornerradius=2, margin=dict(l=8, r=8, t=36, b=8))
    fig.update_yaxes(type="log", tickvals=[1, 10, 100, 1000, 10000], ticktext=["1", "10", "100", "1k", "10k"],
                     title_text="earthquakes (log scale)")
    fig.update_xaxes(title_text="depth below the surface (km)", range=[-10, 710], showgrid=False)
    return fig


# ------------------------------------------------------------------ Q3 when
def _year_colors(years: list[int]) -> dict[int, str]:
    """The latest year in magma, earlier years in grey."""
    return {y: (MAGMA if i == len(years) - 1 else GREY) for i, y in enumerate(years)}


def monthly_lines(monthly: pd.DataFrame) -> go.Figure:
    """One line per year: earthquakes per month, the peak labelled."""
    years = sorted(monthly["year"].unique())
    colors = _year_colors(years)
    fig = go.Figure()
    for year in years:
        sub = monthly[monthly["year"] == year]
        fig.add_trace(go.Scatter(
            x=[MONTHS[m - 1] for m in sub["month"]], y=sub["quakes"], name=str(year), mode="lines+markers",
            line=dict(color=colors[year], width=3.5, shape="spline", smoothing=0.6),
            marker=dict(size=8, color=colors[year]),
            hovertemplate=f"%{{x}} {year}: %{{y:,}} earthquakes<extra></extra>",
        ))
    top = int(monthly["quakes"].max()) if len(monthly) else 0
    if top > 0:
        peak = monthly.loc[monthly["quakes"].idxmax()]
        fig.add_annotation(x=MONTHS[int(peak["month"]) - 1], y=peak["quakes"],
                           text=f"<b>{top:,}</b> in {MONTHS[int(peak['month']) - 1]} {int(peak['year'])}",
                           showarrow=True, arrowcolor=MUTED, arrowwidth=1.5, ax=90, ay=-6,
                           font=dict(color=TEXT, size=14), bgcolor=BG_CARD, bordercolor=LINE, borderpad=7)
    _style(fig, 360)
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(range=[0, top * 1.15 if top else 1])
    return fig


def monthly_bars(monthly: pd.DataFrame) -> go.Figure:
    """Grouped bars per month, one colour per year, the peak labelled."""
    years = sorted(monthly["year"].unique())
    colors = _year_colors(years)
    fig = go.Figure()
    for year in years:
        sub = monthly[monthly["year"] == year]
        fig.add_trace(go.Bar(
            x=[MONTHS[m - 1] for m in sub["month"]], y=sub["quakes"], name=str(year),
            marker=dict(color=colors[year]),
            hovertemplate=f"%{{x}} {year}: %{{y:,}} earthquakes<extra></extra>",
        ))
    top = int(monthly["quakes"].max()) if len(monthly) else 0
    if top > 0:
        peak = monthly.loc[monthly["quakes"].idxmax()]
        fig.add_annotation(x=MONTHS[int(peak["month"]) - 1], y=peak["quakes"], yshift=16, showarrow=False,
                           text=f"<b>{top:,}</b>", font=dict(color=MAGMA, size=16))
    _style(fig, 400)
    fig.update_layout(barmode="group", bargap=0.22, bargroupgap=0.08)
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(range=[0, top * 1.15 if top else 1])
    return fig


def change_bars(change: pd.DataFrame, before_year: int, after_year: int) -> go.Figure:
    """Diverging bars: regions with more strong earthquakes in the later year (magma) or fewer (blue)."""
    colors = [MAGMA if c > 0 else SEA for c in change["change"]]
    fig = go.Figure(go.Bar(
        x=change["change"], y=[_label(r) for r in change["region_name"]], orientation="h",
        marker=dict(color=colors), text=[f"{c:+,}" for c in change["change"]], textposition="outside",
        cliponaxis=False, textfont=dict(color=TEXT, size=14),
        customdata=np.stack([change["before"], change["after"]], axis=-1),
        hovertemplate=f"<b>%{{y}}</b><br>{before_year}: %{{customdata[0]:,}} → {after_year}: %{{customdata[1]:,}}"
                      "<extra></extra>",
    ))
    _style(fig, 40 * len(change) + 40)
    low, high = min(int(change["change"].min()), 0), max(int(change["change"].max()), 0)
    pad = (high - low) * 0.38 or 1          # room for the "+1,737" labels outside the bars
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=TEXT, size=14), ticksuffix="  ")
    fig.update_xaxes(range=[low - pad, high + pad], zeroline=True, zerolinecolor=MUTED, zerolinewidth=1.5,
                     showgrid=False, showticklabels=False)
    fig.update_layout(margin=dict(l=8, r=8, t=4, b=4), bargap=0.3)
    return fig
