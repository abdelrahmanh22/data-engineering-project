# Phase 5: Dashboard

An interactive dashboard on the clean data, answering the project's three questions: **where**, **how deep** and **when** the Earth shakes. It starts with the rest of the stack and needs no login:

```bash
docker compose up -d          # then open http://localhost:8501
```

| | |
|---|---|
| Tool | **Streamlit 1.45 + Plotly 6.1**, in its own container (`dashboard/`, image `eq_dashboard`) |
| Data source | `analytics.vw_dashboard_events` (one row per clean earthquake, with the dimension names), plus the pipeline logs for "The data" tab |
| Access | Every database session is opened with `default_transaction_read_only=on`: the dashboard cannot change data |
| Freshness | Reads the database on load and caches for 10 minutes; **Reload data** in the sidebar reads it again after a Kestra run |
| Offline | The world map outline and the fonts ship in `dashboard/static/`, so the page makes no request to the internet |

## 1. What is on each tab

The **sidebar filters** (year, magnitude range, depth class, regions) apply to every number and chart. Picking regions also zooms the map to them. Two places always use all data, and say so: the *Key findings* cards and *The data* tab.

The **header** shows the result of the last quality checks (51 / 51), when the data was last ingested, and five KPI cards: earthquakes, strong (M4.5+) with the change between the years, major (M6+), the strongest earthquake, and the share of shallow earthquakes.

### Overview

![Overview](images/phase5/1_overview.png)

A world map centred on the Pacific, so the Ring of Fire is whole: colour = depth class, size = magnitude, stars = the five strongest. Below it, one *Key finding* per question, computed from the data on every load (nothing is typed in by hand).

### Where (Question 1)

![Where](images/phase5/2_where.png)

Regions ranked by M4.5+ earthquakes, with the strongest earthquakes as a table. The toggle **Count small earthquakes too** shows why we compare at M4.5+: with small earthquakes the United States jumps to first place, because its dense local networks record tiny earthquakes that go unrecorded elsewhere.

### How deep (Question 2)

![How deep](images/phase5/3_how_deep.png)

The depth mix (shallow < 70 km, intermediate 70–300 km, deep > 300 km) per region within one magnitude band, and the distribution of depths on a log scale: most earthquakes are shallow, with a second hump of deep earthquakes at 500–650 km, mostly south of the Fiji Islands.

### When (Question 3)

![When](images/phase5/4_when.png)

Strong earthquakes per month for both years, one region month by month (default: the region that changed most), and the regions with the biggest change between the years.

### The data

![The data](images/phase5/5_the_data.png)

What the pipeline did before any chart was drawn: raw events → cleaning rules (from `analytics.cleaning_log`) → clean rows → quality checks (from `analytics.quality_log`), and how many measurement errors USGS did not report (stored as 0 with a `has_*` flag, see [`DATA_QUALITY.md`](../DATA_QUALITY.md#missing-values-no-null-in-the-analytics-tables)).

## 2. The findings, checked against the SQL views

The dashboard computes its numbers in pandas (`dashboard/metrics.py`) with the same rules as the views in `sql/04_analytics_views.sql`. On the data of 5 Dec 2026 both give the same results:

| Finding | Dashboard | SQL view |
|---|---|---|
| Most M4.5+ earthquakes | Russia 2,005, Indonesia 1,297, Japan 1,152 | `vw_region_strength`: same |
| Most M6+ earthquakes | Russia 34 | `vw_region_strength.quakes_m6_plus`: 34 |
| Depth mix, M4.5–6.0 | Japan 84 / 13 / 3 %, Tonga 65 / 28 / 7 % | `vw_depth_profile`: 83.9 / 13.1 / 3.0, 64.9 / 28.2 / 7.0 |
| Busiest month | Russia, Jul 2025: 706 (Jul 2024: 9) | `vw_monthly_activity`: 706, same month last year 9 |
| Change in M4.5+ worldwide | +34 % (6,397 → 8,559) | same counts from `fact_earthquake` |

## 3. Design decisions

| Decision | Why |
|---|---|
| Streamlit + Plotly, not Metabase or Power BI | Full control over the design (the dashboard uses the same colours and fonts as the presentation); runs in Docker with the rest of the stack, on any laptop, with one command; Python, which the whole team knows. Metabase's free version cannot be restyled, and Power BI runs only on Windows outside Docker. |
| One wide view `vw_dashboard_events` | The JOINs live in the database once; the dashboard reads one view and filters it in memory (54,000 rows), so every filter reacts instantly. |
| Regional comparisons at M4.5+ | Same rule as Phase 3: small earthquakes are recorded only where sensors are dense, mostly in the United States. |
| Read-only sessions | A dashboard should never be able to change the data it shows. |
| Offline assets | The presentation laptop may have no internet; the map outline (Natural Earth, public domain) and fonts (SIL Open Font License) are bundled, see `dashboard/static/README.md`. |
| Colours | Magma = shallow and highlights, amber = intermediate, sea blue = deep, grey = the earlier year. The same in every chart and in the presentation. |

## 4. Files

| File | What it does |
|---|---|
| `dashboard/app.py` | The page: sidebar filters, header, KPI cards, the five tabs |
| `dashboard/metrics.py` | The calculations (pure pandas, unit-tested) |
| `dashboard/charts.py` | The Plotly figures, in one style |
| `dashboard/data.py` | Read-only queries, cached for 10 minutes |
| `dashboard/style.css` | The visual design |
| `dashboard/.streamlit/config.toml` | Theme colours, no usage statistics, static file serving |
| `dashboard/Dockerfile`, `requirements.txt` | The `eq_dashboard` image |
| `sql/04_analytics_views.sql` | `vw_dashboard_events` added at the end |
| `tests/test_dashboard_metrics.py` | 12 unit tests for the calculations |

Tests (12 passed):

```bash
docker compose run --rm --no-deps -v ./tests:/app/tests --entrypoint python dashboard -m pytest tests/test_dashboard_metrics.py -q
```

Every tab was also clicked through in a headless browser with different filters (one year, one region, small earthquakes on): no errors.
