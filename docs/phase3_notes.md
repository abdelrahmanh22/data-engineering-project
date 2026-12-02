# Phase 3: Cleaning, Relational Modeling and Loading

> **Updated in Phase 4:** the transform now runs as three steps (`--step clean`, `load`, `checks`) with a staging table between clean and load, and the raw table holds one row per event (UPSERT), so rule 1 normally removes 0 rows. See [`phase4_notes.md`](phase4_notes.md). The counts below are from the run of 23 Nov 2026, when raw still held two copies of every event.

A Python job in its own container (`transform`) reads the raw layer, cleans it with pandas, checks it, and loads a star schema in the `analytics` schema of PostgreSQL. Data quality checks run before and after the load; any failure stops the pipeline. The checks are documented in [`DATA_QUALITY.md`](../DATA_QUALITY.md).

| | |
|---|---|
| Code | [`scripts/transform.py`](../scripts/transform.py) (pipeline), [`scripts/cleaning.py`](../scripts/cleaning.py) (rules), [`scripts/quality.py`](../scripts/quality.py) (pre-load checks) |
| SQL | [`sql/03_analytics_schema.sql`](../sql/03_analytics_schema.sql) (DDL), [`sql/04_analytics_views.sql`](../sql/04_analytics_views.sql) (views), [`sql/quality_checks.sql`](../sql/quality_checks.sql) (post-load checks), [`sql/05_analysis_queries.sql`](../sql/05_analysis_queries.sql) (JOIN queries) |
| Tests | [`tests/test_cleaning.py`](../tests/test_cleaning.py) (22 tests), [`sql/tests/`](../sql/tests) (bad-data scenarios) |
| Run it | `docker compose run --rm transform` (details in the [README](../README.md#clean-and-load-phase-3)) |
| Run used for this document | 2026-11-23, raw 108,930 rows → clean **54,023** earthquakes, 45 checks passed, 7.5 s |

## 1. How the data flows

```
raw_data.earthquakes  ──read──>  transform container (pandas)  ──load──>  analytics star schema  ──>  3 views
  (untouched, text)               1. 7 cleaning rules                    fact_earthquake + 4 dims
                                  2. 36 pre-load checks  ── fail ──> STOP, nothing loaded
                                  3. load in ONE transaction
                                  4. 15 post-load SQL checks ── fail ──> ROLLBACK, STOP
                                  5. COMMIT
```

- The raw layer is **only read**. The clean data lives in a separate schema (`analytics`), so raw and clean can always be compared (reconciliation check).
- **Full reload:** every run empties the star schema tables and loads them again inside one transaction. Running it twice gives exactly the same tables (tested), so it never creates duplicates. Phase 5 can switch to UPSERT for incremental loads.
- The views are read live from the tables, so they always show the latest load.

## 2. Cleaning rules and row counts

The raw table is append-only: it held two full ingestion runs (17 and 18 Nov 2026), so every event appears twice.

| # | Rule | Rows before | Rows after | Affected | Decision |
|---|---|---:|---:|---:|---|
| 1 | Remove duplicate event ids | 108,930 | 54,465 | 54,465 removed | Keep the version with the latest `updated` (USGS revision time); if equal, the latest load. 5 events really were revised between the two runs. |
| 2 | Keep only `type = earthquake` | 54,465 | 54,023 | 442 removed | 415 mining explosions, 9 ice quakes, 7 other events, 6 explosions, 2 landslides, 1 quarry blast, 1 mine collapse, 1 volcanic eruption. They stay in the raw layer. |
| 3 | Fix text formatting | 54,023 | 54,023 | 16 rows fixed | Trim spaces and collapse double spaces (`"Southern Tibetan Plateau "`), lower-case the code columns (`magtype`, `net`, `type`, `status`). |
| 4 | Cast types | 54,023 | 54,023 | 0 failed | `time`, `updated` → `timestamptz` (UTC); `latitude`, `longitude`, `depth`, `mag`, error columns → numbers. A value that cannot be converted becomes NULL, and the pre-load checks then stop the run if it is a required column. |
| 5 | Missing values | 54,023 | 54,023 | 3,727 rows | Only the optional error columns are missing (`mag_error` 5.94%, `horizontal_error` 6.31%, `depth_error` 1 row). *Updated 2026-12-02:* they are no longer left NULL. Each gets a true/false flag (`has_mag_error`, …: false = not reported by USGS) and the missing value becomes 0, so a 0 with flag false means "not reported", not "no error". Required columns are never filled; a missing one stops the run. See [`DATA_QUALITY.md`](../DATA_QUALITY.md#missing-values-no-null-in-the-analytics-tables). |
| 6 | Extract region from `place` | 54,023 | 54,023 | all rows | See the region rules below. 267 regions: 148 countries/territories, 119 sea/ridge/remote regions. |
| 7 | Add `depth_class` and `mag_band` | 54,023 | 54,023 | all rows | shallow < 70 km (42,196), intermediate 70–300 km (9,479), deep > 300 km (2,348); M2.5-4.5 (39,067), M4.5-6.0 (14,712), M6.0+ (244). Lower bound included, upper excluded. |

**Not dropped:** invalid values (e.g. latitude 200, magnitude -1). The cleaning never silently removes an impossible value: it would hide a broken source. The pre-load checks stop the pipeline instead (tested, see `DATA_QUALITY.md`).

### Region rules (rule 6)

| Rule | Example | Region | Rows |
|---|---|---|---:|
| Named event: look inside the name | "2025 Kamchatka Peninsula, Russia Earthquake" | Russia | 16 |
| US state name or code after the last comma | "44 km S of Ugashik, Alaska", "…, CA" | United States | 18,606 |
| Text after the last comma (" region" removed) | "Izu Islands, Japan region" | Japan | 29,747 |
| No comma: a sea, ridge or remote area, kept as is | "Mid-Indian Ridge" | Mid-Indian Ridge (type `region`) | 5,663 |
| No comma but a country | "Burma", "Southern Alaska", "South Australia" | Myanmar, United States, Australia | 7 |

Special cases: aliases `MX` → Mexico, `Burma (Myanmar)` → Myanmar, `Federated States of Micronesia` → Micronesia. **"Georgia"** is both a US state and a country: a western longitude (< 0) means the US state (1 row), otherwise the country (13 rows). US territories (Puerto Rico, Guam, U.S. Virgin Islands, Northern Mariana Islands, American Samoa) are kept as their own regions, as USGS names them.

## 3. Relational model (star schema)

```mermaid
erDiagram
    dim_date ||--o{ fact_earthquake : "date_key"
    dim_region ||--o{ fact_earthquake : "region_key"
    dim_mag_type ||--o{ fact_earthquake : "mag_type_key"
    dim_network ||--o{ fact_earthquake : "network_key"

    fact_earthquake {
        text event_id PK "USGS id"
        int date_key FK
        int region_key FK
        int mag_type_key FK
        int network_key FK
        timestamptz event_time "UTC"
        float latitude "-90..90"
        float longitude "-180..180"
        float depth_km "-10..800"
        float magnitude "2.5..10"
        text depth_class "shallow/intermediate/deep"
        text mag_band "M2.5-4.5/M4.5-6.0/M6.0+"
        text status "reviewed/automatic"
        text place
        float mag_error "0 when not reported"
        float depth_error "0 when not reported"
        float horizontal_error "0 when not reported"
        boolean has_mag_error "false = not reported"
        boolean has_depth_error "false = not reported"
        boolean has_horizontal_error "false = not reported"
        timestamptz usgs_updated_at
    }
    dim_date {
        int date_key PK "YYYYMMDD"
        date full_date UK
        smallint year
        smallint quarter
        smallint month
        text month_name
        smallint day_of_week "ISO 1=Mon"
        boolean is_weekend
    }
    dim_region {
        int region_key PK
        text region_name UK
        text region_type "country/region"
    }
    dim_mag_type {
        int mag_type_key PK
        text mag_type_code UK
        text scale_name
    }
    dim_network {
        int network_key PK
        text network_code UK
    }
```

| Table | Rows | Grain |
|---|---:|---|
| `fact_earthquake` | 54,023 | one earthquake (latest version of one USGS id) |
| `dim_date` | 731 | one calendar day, 2024-01-01 to 2025-12-31 (every day, also days without quakes) |
| `dim_region` | 267 | one region name |
| `dim_mag_type` | 10 | one magnitude scale (mb, ml, md, mww, …) |
| `dim_network` | 16 | one seismic network (us, ak, pr, …) |

**Why a star schema:** the questions slice the same measure (earthquakes, magnitude, depth) by place, time and type. Each dimension is stored once (e.g. "United States" once instead of 18,606 times) and the fact table holds only keys and measures. That is the shape BI tools such as Power BI expect in Phase 6.

**Keys and constraints** (`sql/03_analytics_schema.sql`):
- Primary keys on every table; `event_id` is the USGS id, the dimension keys are integers assigned in sorted order, so the same data always gets the same keys.
- Foreign keys from the fact table to all four dimensions.
- `CHECK` constraints: latitude, longitude, depth and magnitude ranges, allowed values of `depth_class`, `mag_band`, `status`, `region_type`, error columns ≥ 0. The database itself rejects an impossible row even if the Python checks were skipped.
- `UNIQUE` on every natural name (`full_date`, `region_name`, `mag_type_code`, `network_code`).
- Indexes on the four foreign keys, `event_time` and `magnitude` (the columns every JOIN and filter uses).

## 4. JOINs and analytical views

The fact table stores only keys, so every question needs a JOIN on the key to bring back the names (e.g. `fact_earthquake.region_key = dim_region.region_key`). Exploration queries are in [`sql/05_analysis_queries.sql`](../sql/05_analysis_queries.sql).

| View | Question | JOINs | Result (2024–2025) |
|---|---|---|---|
| `vw_region_strength` | 1. Where are the most M4.5+ quakes, and the strongest? | fact ⋈ dim_region | Russia 2,005 M4.5+ / 34 M6+ / max 8.8; Indonesia 1,297; Japan 1,152 (22 M6+) |
| `vw_depth_profile` | 2. Share of shallow / intermediate / deep by region and magnitude band | fact ⋈ dim_region, window function for the share | Japan M4.5-6.0: 83.9% shallow; Tonga: 64.9% shallow, 28.2% intermediate |
| `vw_monthly_activity` | 3. Which regions changed most, which months spike? | fact ⋈ dim_date, CROSS JOIN regions × months, LEFT JOIN for zero months and for the same month last year | Russia July 2025: 706 vs 9 (Kamchatka M8.8 aftershocks) |

Regional comparisons use magnitude 4.5+ only: below 4.5, 98–100% of the events come from dense US regional networks (`ak`, `pr`, `nc`, `hv`, `tx`), which would make the United States look more active than it is (query 6 in `05_analysis_queries.sql`).

Checks against our Phase 1 profile: 2024 has 24,954 earthquakes, 6,397 M4.5+, 99 M6+, average depth 65.6 km; 2025 has 8,559 M4.5+ and 145 M6+. 2025 has 29,069 earthquakes, 41 more than the 9 Nov snapshot, because USGS added 41 September 2025 events since then.

## 5. Running it

```bash
docker compose run --rm transform                 # clean + checks + load + checks
docker compose run --rm transform --checks-only   # only the post-load SQL checks
```

Unit tests (22, all passing):

```bash
docker compose run --rm -v ./tests:/app/tests --entrypoint python transform -m pytest tests -q
```

## 6. Tools and help

Python 3.12, pandas 2.2.3, numpy 2.1.3, psycopg2 2.9.10, pytest 8.3.3, PostgreSQL 16, Docker Compose. Written with help from an AI assistant (Claude); every number above comes from running the code on our database.
