# Data Quality Rules

The pipeline checks the data twice: **before** loading (Python, on the cleaned rows) and **after** loading (SQL, on the tables). A failed check never produces a warning that can be ignored: the pipeline logs every failed check with its threshold and actual value, stops, and exits with a **non-zero exit code (1)**, so Docker and later Kestra see the step as failed.

| | Where | When | On failure |
|---|---|---|---|
| Pre-load checks | [`scripts/quality.py`](scripts/quality.py) | after cleaning, before any insert | stop; **nothing** is written to the star schema tables (only the logs) |
| Post-load checks | [`sql/quality_checks.sql`](sql/quality_checks.sql) | after the load, **inside the same transaction** | **ROLLBACK**: the previous good data stays; stop |
| Database constraints | [`sql/03_analytics_schema.sql`](sql/03_analytics_schema.sql) | on every insert | PostgreSQL rejects the row; the transaction fails and is rolled back |

In Kestra (Phase 4) the same checks run in the `clean`, `load` and `quality_checks` tasks: a failed check turns its task red and the later tasks do not run (screenshots in [`docs/phase4_notes.md`](docs/phase4_notes.md#4-monitoring-and-debugging-a-failure)).

Every check result is also saved in the table `analytics.quality_log` (run id, stage, check, threshold, actual, passed), and every cleaning rule in `analytics.cleaning_log`. Each run writes a log file to `logs/` (git-ignored).

## 1. Pre-load checks (Python)

| # | Check | Threshold | Protects against |
|---|---|---|---|
| 1 | Raw table has all 22 API columns + 3 lineage columns | 0 missing | the source or the raw table changed shape |
| 2 | Raw row count | > 0 | an empty or failed ingestion |
| 3 | Clean row count | > 0 | a cleaning rule that removed everything |
| 4 | `event_id` unique after deduplication | 0 duplicates | a broken deduplication rule |
| 5–17 | No NULL in each required column: `event_id`, `event_time`, `latitude`, `longitude`, `depth_km`, `magnitude`, `mag_type`, `network`, `status`, `place`, `region_name`, `region_type`, `usgs_updated_at` | 0 NULLs each | missing values, and values that could not be converted to a number or date |
| 18 | Latitude | −90 to 90 | impossible coordinates |
| 19 | Longitude | −180 to 180 | impossible coordinates |
| 20 | Magnitude | 2.5 to 10 | negative or impossible magnitudes; anything below our 2.5 request |
| 21 | Depth | −10 to 800 km | impossible depths (negative depths down to −3.5 km are real: USGS measures from sea level) |
| 22–33 | Four checks for each error column (`mag_error`, `depth_error`, `horizontal_error`) and its flag (`has_mag_error`, `has_depth_error`, `has_horizontal_error`): | | |
| | · value and flag not NULL | 0 NULLs | a missing value that was not filled |
| | · value not negative | 0 negative | impossible uncertainties |
| | · value is 0 when the flag is false | 0 rows | a filled 0 and a real value mixed up |
| | · missing rate (flag = false) | ≤ 10% | the source stops reporting quality data (today: 5.94%, 0.00%, 6.31%) |
| 34 | `status` is `reviewed` or `automatic` | 0 other values | unknown categories |
| 35 | `event_time` between 2000-01-01 and now | 0 outside | broken timestamps (future or wrong century) |
| 36 | `usgs_updated_at` not before `event_time` | 0 rows | swapped or broken timestamps |

## 2. Post-load checks (SQL)

Run inside the load transaction; also runnable on their own in pgAdmin (open `sql/quality_checks.sql`, press F5) or with `docker compose run --rm transform --checks-only`.

| # | Check | Threshold | Protects against |
|---|---|---|---|
| 1 | Fact rows loaded | > 0 | an empty load |
| 2 | `event_id` unique (primary key) | 0 duplicates | duplicate earthquakes |
| 3–6 | Every fact row has its `dim_date`, `dim_region`, `dim_mag_type`, `dim_network` row (LEFT JOIN … IS NULL) | 0 orphans each | broken foreign keys |
| 7 | No NULL in any fact column, error columns and `has_*` flags included | 0 rows | incomplete rows |
| 8 | Missing rate of each error column (`has_*` = false) | ≤ 10% | missing quality data |
| 9–12 | Latitude, longitude, magnitude, depth in range | 0 outside | impossible values |
| 13 | `depth_class` and `mag_band` agree with `depth_km` and `magnitude` | 0 mismatches | a bug in the derived columns |
| 14 | `date_key` = UTC date of `event_time` | 0 mismatches | time-zone or date-key bugs |
| 15 | **Raw vs clean reconciliation:** fact rows = latest version of every raw event with type earthquake | equal | rows lost or added between raw and clean |

Rows that are *meant* to disappear between raw and clean are accounted for in `analytics.cleaning_log`: in the run of 2026-11-23, 108,930 raw rows − 54,465 older duplicate versions − 442 non-earthquakes = **54,023** clean rows = 54,023 expected by check 15.

## 3. Database constraints (last line of defence)

Primary keys on all five tables, foreign keys from the fact to the four dimensions, `UNIQUE` on dimension names, `NOT NULL` on every fact column, and `CHECK` constraints on latitude, longitude, depth, magnitude, error columns, `depth_class`, `mag_band`, `status` and `region_type`. Three more `CHECK` constraints tie each error column to its flag: `has_mag_error OR mag_error = 0` (and the same for depth and horizontal error).

## Missing values: no NULL in the analytics tables

USGS does not report every measurement error (`mag_error` 5.94% of events, `horizontal_error` 6.31%, `depth_error` 1 event). The analytics tables never store NULL for them. The cleaning rule *handle missing values* does two things for each error column:

1. adds a true/false flag: `has_mag_error` is **true** when USGS reported the value, **false** when it did not;
2. fills the missing value with **0**.

| `mag_error` | `has_mag_error` | Meaning |
|---|---|---|
| 0.12 | true | USGS reported a magnitude error of 0.12 |
| 0 | false | USGS did not report it; the 0 is a filler, not "no error" |

Any analysis of the error columns must filter on the flag first, e.g. `avg(mag_error) FILTER (WHERE has_mag_error)`; without the filter the fillers would pull the average down. Required columns are never filled: a missing one stops the run. The raw layer (`raw_data.earthquakes`) keeps the data exactly as received, so empty fields stay empty there.

## 4. Test runs (logs)

### Run of 2026-12-02 in Kestra, after the "no NULL" change

```
06:27:53 UTC | INFO | clean 5. handle missing values (optional columns: 0 + has_* flag): 54034 -> 54034 rows (affected 3727) | rows with a missing optional error value: filled with 0, flag set to false
06:27:53 UTC | INFO | pre-load check PASS clean: mag_error and has_mag_error not null | threshold: 0 nulls | actual: 0
06:27:53 UTC | INFO | pre-load check PASS clean: mag_error is 0 when has_mag_error is false | threshold: 0 rows | actual: 0
06:27:53 UTC | INFO | pre-load check PASS clean: mag_error missing rate (has_mag_error = false) | threshold: <= 10.0% | actual: 5.94%
…
06:27:53 UTC | INFO | pre-load checks: 36 passed, 0 failed
06:28:04 UTC | INFO | post-load check PASS no NULL in any fact column (error columns and flags included) | threshold: 0 rows | actual: 0
06:28:04 UTC | INFO | post-load check PASS missing rate of each error column (has_* = false) | threshold: <= 10% | actual: 6.31%
06:28:04 UTC | INFO | post-load checks: 15 passed, 0 failed
```

A count over every column of `analytics.fact_earthquake` (54,034 rows) found 0 NULLs.

The runs below are from 2026-11-23, before this change, when the error columns were still NULL and there were 30 pre-load checks (shortened: "…" replaces repeated PASS lines).

### Pass: normal run

```
13:35:14 UTC | INFO    | run 932d6112-… started (full transform)
13:35:15 UTC | INFO    | read raw_data.earthquakes: 108930 rows, 54465 distinct ids, 2 ingestion runs
13:35:17 UTC | INFO    | pre-load check PASS raw: all 22 API columns + lineage columns present | threshold: 0 missing | actual: 0 missing
…
13:35:17 UTC | INFO    | pre-load check PASS clean: latitude in range | threshold: -90.0 to 90.0, 0 outside | actual: 0 outside
13:35:17 UTC | INFO    | pre-load check PASS clean: horizontal_error null rate | threshold: <= 10.0% | actual: 6.31%
13:35:17 UTC | INFO    | pre-load checks: 30 passed, 0 failed
13:35:21 UTC | INFO    | loaded analytics.fact_earthquake: 54023 rows
13:35:22 UTC | INFO    | load committed
13:35:22 UTC | INFO    | post-load check PASS every fact row has a dim_region row | threshold: 0 orphans | actual: 0
…
13:35:22 UTC | INFO    | post-load check PASS clean rows = latest raw earthquakes (reconciliation) | threshold: 54023 expected | actual: 54023
13:35:22 UTC | INFO    | post-load checks: 15 passed, 0 failed
13:35:22 UTC | INFO    | run 932d6112-… finished: raw 108930 rows -> clean 54023 rows (267 regions, 731 days) in 7.5 s
exit code: 0
```

### Fail 1: bad row in the raw layer (latitude 200, magnitude −1)

`sql/tests/inject_bad_row.sql` adds one impossible earthquake to the raw layer, tagged so it can be removed exactly.

```
13:36:07 UTC | INFO    | read raw_data.earthquakes: 108931 rows, 54466 distinct ids, 3 ingestion runs
13:36:10 UTC | ERROR   | pre-load check FAIL clean: latitude in range | threshold: -90.0 to 90.0, 0 outside | actual: 1 outside
13:36:10 UTC | ERROR   | pre-load check FAIL clean: magnitude in range | threshold: 2.5 to 10.0, 0 outside | actual: 1 outside
13:36:10 UTC | INFO    | pre-load checks: 28 passed, 2 failed
13:36:10 UTC | ERROR   | PIPELINE STOPPED: pre-load checks failed: nothing was loaded (run cf4a5522-…)
exit code: 1
```

Afterwards the fact table still had its 54,023 rows (nothing loaded). `sql/tests/remove_test_rows.sql` removed the test row.

### Fail 2: broken clean table (10 rows lost)

`sql/tests/break_clean_table.sql` deletes 10 fact rows; then `transform --checks-only`:

```
13:36:16 UTC | ERROR   | post-load check FAIL clean rows = latest raw earthquakes (reconciliation) | threshold: 54023 expected | actual: 54013
13:36:16 UTC | INFO    | post-load checks: 14 passed, 1 failed
13:36:16 UTC | ERROR   | PIPELINE STOPPED: post-load checks failed (run fb1ce133-…)
exit code: 1
```

A normal run afterwards reloaded all 54,023 rows; a second run gave the identical result (idempotent full reload).

### Fail 3: a check failing during a load is rolled back

A test run removed 5 rows inside the load transaction before the post-load checks ran:

```
13:37:21 UTC | ERROR   | post-load checks failed: load ROLLED BACK, previous data kept
13:37:21 UTC | ERROR   | PIPELINE STOPPED: post-load checks failed: load rolled back (run 126605a4-…)
exit 1
```

The fact table had 54,023 rows before and after.

### Unit tests

`tests/test_cleaning.py`: 22 tests for the region rules, depth and magnitude bands, deduplication, type filter, type casting, and the pre-load checks (they pass on good data and catch latitude 200, magnitude −1 and an unreadable depth). All 22 pass.

## 5. Failure policy

1. Any failed check → ERROR line per failed check (name, threshold, actual) + `PIPELINE STOPPED` + exit code 1.
2. Pre-load failure → nothing is written to the star schema tables (the check results still go to `analytics.quality_log`).
3. Post-load failure → the whole load is rolled back; the previous good tables stay for the dashboard.
4. Fix the cause (source data or code), then run `docker compose run --rm transform` again. Never edit the raw layer to make a check pass; test rows are only added and removed with the files in `sql/tests/`.
