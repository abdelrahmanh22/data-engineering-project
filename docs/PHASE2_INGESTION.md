# Phase 2: Ingestion, Raw Storage and Containerization

> **Updated in Phase 4:** the raw table is no longer append-only. Ingestion now UPSERTs on `id` (one row per USGS event, replaced only by a newer version) so that re-runs never duplicate rows; see [`phase4_notes.md`](phase4_notes.md#3-idempotency-why-re-runs-never-duplicate-rows). The numbers below describe the Phase 2 load of 17 Nov 2026.

A Python script in its own Docker container pulls the USGS earthquake catalog one month at a time and stores every row, untouched, in `raw_data.earthquakes` in PostgreSQL. Every API call is logged to the console, to a log file and to the table `raw_data.ingestion_log`.

| | |
|---|---|
| Code | [`scripts/ingest.py`](../scripts/ingest.py), [`scripts/Dockerfile`](../scripts/Dockerfile), [`scripts/requirements.txt`](../scripts/requirements.txt) |
| Raw tables (DDL) | [`sql/01_raw_schema.sql`](../sql/01_raw_schema.sql) |
| Profiling queries | [`sql/02_raw_profiling.sql`](../sql/02_raw_profiling.sql) |
| Run it | `docker compose run --rm ingest` (details in the [README](../README.md#load-the-data-phase-2)) |
| Load used for this document | run `2be37191…`, 2026-11-17 16:06 UTC, 24 months, **54,465 rows**, 44.8 s |

## 1. How the data flows

```
USGS API ──HTTPS──> ingest container ──network "pipeline", host "postgres"──> PostgreSQL
 /count  (how many events in the month?)            raw_data.earthquakes   (the rows, as text)
 /query  (the month as CSV)                         raw_data.ingestion_log (one row per API call)
```

For each month from `INGEST_START` to `INGEST_END` (default 2024-01 to 2025-12) the script:

1. asks `/count` how many events the month has;
2. downloads the month from `/query` as CSV, retrying temporary errors;
3. checks the header is exactly the 22 expected columns and every row has 22 fields;
4. inserts the rows into `raw_data.earthquakes` and writes a `success` row into `raw_data.ingestion_log` **in one transaction**, so a month is either fully loaded or not at all.

If a month fails, a `failed` row is written to the log, the run stops, and the script exits with code 1. Months loaded before it stay loaded.

## 2. Source: the USGS FDSN Event API

| | |
|---|---|
| Base URL | `https://earthquake.usgs.gov/fdsnws/event/1/` (public, free, no API key) |
| Data request | `query?format=csv&starttime=2024-01-01&endtime=2024-02-01&minmagnitude=2.5&orderby=time-asc` |
| Count request | `count?starttime=2024-01-01&endtime=2024-02-01&minmagnitude=2.5` (returns a plain number) |
| Limit | 20,000 events per `/query` request. Our busiest month, July 2025, has 4,181, so one request per month is safe. The script refuses a month whose `/count` is above 20,000 instead of silently getting a cut-off answer. |
| Format | CSV, UTF-8, one header row, 22 columns (see the [data dictionary](data_dictionary.md)). `place` can contain commas and is quoted, so the script uses Python's `csv` module, not `split(",")`. |
| Times | ISO 8601 in UTC, e.g. `2024-01-01T00:03:15.140Z` |
| Status codes seen | `200` OK. Tested: `404` for a wrong path, `400` for an invalid parameter. `204` (no data) is treated as an empty month. |

`starttime` is inclusive and `endtime` is the first instant of the next month, so months do not overlap (checked: no `id` appears twice in one run).

## 3. Design decisions

| Decision | Why |
|---|---|
| One request per month | Stays far below the 20,000-event limit and makes a failure cost one month, not two years. |
| `/count` before `/query` | Gives an expected number to compare with what we received. A mismatch is logged as a warning, not an error, because USGS can add an event between the two calls. |
| Retry 429 / 500 / 502 / 503 / 504 and connection errors, up to 3 attempts, waiting 2 s then 4 s | These are temporary. Other errors (400, 404) are permanent, so retrying would not help and the month fails at once. |
| All 22 columns stored as `text` | The raw layer keeps exactly what the API sent. Types are fixed in Phase 3, where a bad value can be handled instead of crashing the load. |
| Empty CSV field becomes `NULL` | CSV cannot tell "empty" from "missing"; `NULL` is how SQL counts missing values. This is the only change made to the data. |
| Column names in lower case (`magtype`, not `magType`) | PostgreSQL folds unquoted names to lower case anyway; this avoids quoting every column in every query. |
| Lineage columns `ingested_at`, `source_url`, `run_id` | Every row can be traced to the run and the exact request that loaded it. |
| **Append-only** raw table | Running the ingestion again adds a second copy of each event with a new `run_id` and `ingested_at`. The raw layer is a history of what we received; Phase 3 keeps one row per `id` (the latest `updated`). Idempotent loading of the clean tables is a Phase 5 requirement. |
| Script creates the tables (`CREATE … IF NOT EXISTS`) | `docker-entrypoint-initdb.d` scripts run only when the database volume is empty, and our volumes already exist. Running the DDL at the start of every run works on any laptop and never deletes data. |
| `ingest` service in the `jobs` profile | It is a job that runs and exits, not a server. Without the profile, every `docker compose up -d` would download two years of data again. In Phase 5 Kestra will trigger it. |
| Build context is the repo root, plus `.dockerignore` | The image needs `scripts/` and `sql/`. `.dockerignore` keeps `.env`, data files and `.git` out of the image. |
| `requests` + `psycopg2-binary`, pinned versions | Small, standard libraries. pandas is not needed to store text unchanged. |
| Inside Docker: host `postgres`, port `5432` | Containers reach each other by service name on the `pipeline` network. `POSTGRES_PORT` in `.env` is only the port on the laptop. |

## 4. Logging

Every run logs three ways:

1. **Console** (what `docker compose run` shows), in UTC:
   ```
   2026-11-17 16:06:06 UTC | INFO    | run 2be37191-…: 24 month(s) 2024-01..2025-12, magnitude >= 2.5, log file ingest_20261117T160606Z_2be37191.log
   2026-11-17 16:06:41 UTC | INFO    | GET https://earthquake.usgs.gov/fdsnws/event/1/query?format=csv&starttime=2025-07-01&endtime=2025-08-01&minmagnitude=2.5&orderby=time-asc -> HTTP 200 (attempt 1)
   2026-11-17 16:06:42 UTC | INFO    | 2025-07: 4181 rows inserted (expected 4181) in 2.34 s
   2026-11-17 16:06:51 UTC | INFO    | run 2be37191-… finished: 24 month(s), 54465 rows inserted in 44.8 s
   ```
2. **Log file**, one per run, in `logs/` on the laptop (git-ignored).
3. **Table `raw_data.ingestion_log`**, one row per month: `run_id`, `month`, `source_url`, `http_status`, `attempts`, `expected_rows`, `rows_received`, `rows_inserted`, `duration_seconds`, `status`, `error_message`, `started_at`, `finished_at`.

A failed request, as it was logged during testing (wrong API path):

```
2026-11-17 16:05:41 UTC | ERROR   | 2024-02 FAILED: /count answered HTTP 404: <!DOCTYPE HTML PUBLIC … 404 Not Found … Stopping; months before it stay loaded.
```

An unreachable server is retried before failing:

```
WARNING | GET https://no-such-host.invalid/x/count?… failed on attempt 1: HTTPSConnectionPool(…)
INFO    | retrying in 2 s
WARNING | GET … failed on attempt 2: …
INFO    | retrying in 4 s
WARNING | GET … failed on attempt 3: …
ERROR   | 2024-04 FAILED: no valid answer after 3 attempts. Stopping; months before it stay loaded.
```

## 5. Proof of raw data persistence

```sql
SELECT month, http_status, attempts, expected_rows, rows_inserted, duration_seconds, status
FROM raw_data.ingestion_log ORDER BY month;
```

| Month | Rows | Month | Rows |
|---|---:|---|---:|
| 2024-01 | 2,249 | 2025-01 | 2,258 |
| 2024-02 | 2,161 | 2025-02 | 2,186 |
| 2024-03 | 1,918 | 2025-03 | 2,238 |
| 2024-04 | 2,279 | 2025-04 | 2,141 |
| 2024-05 | 2,159 | 2025-05 | 2,022 |
| 2024-06 | 1,990 | 2025-06 | 2,010 |
| 2024-07 | 2,061 | 2025-07 | **4,181** |
| 2024-08 | 2,015 | 2025-08 | 3,082 |
| 2024-09 | 1,817 | 2025-09 | 2,340 |
| 2024-10 | 2,073 | 2025-10 | 2,016 |
| 2024-11 | 1,838 | 2025-11 | 1,948 |
| 2024-12 | 2,593 | 2025-12 | 2,890 |
| **2024** | **25,153** | **2025** | **29,312** |

All 24 months: HTTP 200 on the first attempt, rows received = rows expected = rows inserted. Total **54,465** rows, equal to the API's `/count` for the whole period at load time.

```sql
SELECT count(*) AS raw_rows, count(DISTINCT id) AS distinct_events FROM raw_data.earthquakes;
-- raw_rows 54465 | distinct_events 54465
```

### How we checked the load is exact

- **Field by field:** we downloaded every month again and compared it with the database. All 54,465 rows were identical in all 22 columns (empty = `NULL`).
- **Encoding:** 5,108 `place` values contain non-ASCII letters (e.g. `Ollagüe, Chile`, `Copiapó, Chile`, `Kuril’sk, Russia`) and are stored correctly.
- **Failure paths tested:** a re-run of one month (stored a second copy with a new `run_id`, as designed); a wrong API path (HTTP 404 → `failed` log row, exit code 1); an unreachable host (3 attempts, then `failed`); a temporary 503 followed by 200 (retried, then succeeded); a 400 (no retry); an invalid month and a start after the end (refused before any request).

The rows from those tests were deleted before the final load, so the table holds exactly one complete run.

## 6. Profiling findings

From [`sql/02_raw_profiling.sql`](../sql/02_raw_profiling.sql), on the latest copy of each event (54,465 events).

**Duplicates.** `id` is unique: 54,465 rows, 54,465 ids, no `id` twice within a run, no row without an `id`.

**Missing values.** None in `time`, `latitude`, `longitude`, `depth`, `mag`, `magtype`, `net`, `id`, `updated`, `place`, `type`, `status`, `locationsource`, `magsource`.

| Column | Missing | % |
|---|---:|---:|
| `horizontalerror` | 3,424 | 6.29 |
| `magerror` | 3,226 | 5.92 |
| `magnst` | 2,989 | 5.49 |
| `dmin` | 2,944 | 5.41 |
| `gap` | 2,861 | 5.25 |
| `nst` | 2,855 | 5.24 |
| `deptherror` | 1 | 0.00 |
| `rms` | 1 | 0.00 |

These are station-quality fields that some networks do not report; none of them is needed to answer our three questions.

**Data types.** Everything arrives as text. Every value casts to its target type: 0 bad values in `time` and `updated` (timestamptz), `latitude`, `longitude`, `depth`, `mag` (numeric), `nst`, `magnst` (integer).

**Ranges.**

| | Min | Max |
|---|---|---|
| `time` | 2024-01-01 00:03:15 UTC | 2025-12-31 23:57:05 UTC |
| `latitude` | -73.22 | 87.08 |
| `longitude` | -179.9991 | 179.9994 |
| `depth` (km) | **-3.5** | 671.0 |
| `mag` | 2.5 | 8.8 |

**146 events have a negative depth.** This is valid: USGS measures depth from sea level, so an event under a mountain or volcano can be "above" it. Phase 4 must not use a "depth ≥ 0" rule.

**Categories.**

- `type`: earthquake 54,023 · mining explosion 415 · ice quake 9 · other event 7 · explosion 6 · landslide 2 · quarry blast, volcanic eruption, mine collapse 1 each. So **442 rows are not earthquakes**.
- `status`: reviewed 53,821 · automatic 644.
- `magtype`: 11 scales; mb 29,392 · ml 16,661 · md 4,192 · mww 2,649 · mwr 1,129 · mw 260 · mb_lg 165 · mwb 10 · mh 5 · ms_vx 1 · mlr 1.
- `net`: 16 networks; `us` 42,198, then the US regional networks `ak` 3,564, `pr` 3,052, `nc` 1,449, `hv` 1,249, `tx` 1,140, `ci` 953, `nn` 476 …

**`place` formats.** 47,078 look like "44 km S of Ugashik, Alaska"; 5,670 have no comma (region only, e.g. "Reykjanes Ridge"); 16 are named events ending in "Earthquake"; 5,108 contain non-ASCII letters.

**Revisions.** Most events were last updated 30–365 days after they happened (51,657); 636 more than a year later; the most recent update was on the day of the load (2026-11-17).

**Compared with our Nov 9 snapshot (54,424 rows):**

- 41 new events, all reviewed earthquakes from September 2025: USGS added them after Nov 9.
- 30 events have a newer `updated` value; none changed magnitude or status.
- No event disappeared.

This is the behaviour our design is built for: the catalog keeps changing after publication, so loads on different days differ, and Phase 3 must keep only the latest version of each `id`.

## 7. What this means for the next phases

- **Phase 3:** filter `type = 'earthquake'` (54,023 rows); deduplicate by `id`, keeping the latest `updated`; cast with the types confirmed above; parse `place` using the four formats; keep times in UTC.
- **Phase 4:** checks on `id`, `time`, `latitude`, `longitude`, `depth`, `mag` (all have 0 missing today); latitude −90..90, longitude −180..180, magnitude ≥ 2.5; **depth may be negative**.
- **Phase 5:** Kestra runs `docker compose run --rm ingest` (or the same image) as the first step.

## 8. Known limitations

- An event revised to below magnitude 2.5 after a load will not be returned by later loads, so its old copy stays in the raw layer.
- Events deleted by USGS are not returned by `/query`, so they are not removed from the raw layer.
- The raw table grows with every full run (by design). Phase 3 always reads the latest copy of each `id`.

## 9. Tools and help

Python 3.12, `requests` 2.32.3, `psycopg2-binary` 2.9.10, PostgreSQL 16, Docker Compose. The code and this document were written with help from an AI assistant (Claude); every number above comes from running the code against the real API and database.
