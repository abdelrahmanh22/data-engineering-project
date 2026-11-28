# Phase 4: Orchestration with Kestra

Kestra runs the whole pipeline in order, on a daily schedule, with no manual step: **ingest → clean → load → quality_checks → row_counts → report**. If any task fails, the tasks after it do not run and the execution turns red. Running the flow again never duplicates a row.

| | |
|---|---|
| Flow | [`flows/main_pipeline.yaml`](../flows/main_pipeline.yaml) (namespace `ecu.earthquakes`, id `main_pipeline`) |
| Kestra service | [`docker-compose.yml`](../docker-compose.yml) services `kestra` + `kestra-postgres`; image built from [`kestra/Dockerfile`](../kestra/Dockerfile) |
| Idempotent code | [`scripts/ingest.py`](../scripts/ingest.py) (UPSERT), [`scripts/transform.py`](../scripts/transform.py) (`--step clean / load / checks`), [`sql/01_raw_schema.sql`](../sql/01_raw_schema.sql), [`sql/03_analytics_schema.sql`](../sql/03_analytics_schema.sql) |
| Kestra UI | <http://localhost:8080>, login `KESTRA_USER` / `KESTRA_PASSWORD` from `.env` |
| Runs used for this document | 2026-11-28, Kestra 2.0.13 |

![Flow topology](images/phase4/1_topology.png)

## 1. Flow structure

| # | Task | Type | What it runs | On failure |
|---|---|---|---|---|
| 1 | `ingest` | `io.kestra.plugin.docker.cli.Run` | `python /app/ingest.py --start {{inputs.start_month}} --end {{inputs.end_month}}` in our `eq_pipeline` image: USGS API → UPSERT into `raw_data.earthquakes` | a month fails after 3 attempts → exit 1 |
| 2 | `clean` | `docker.cli.Run` | `python /app/transform.py --step clean`: 7 cleaning rules + 30 pre-load checks → `analytics.stg_earthquake` | any check fails → nothing staged, exit 1 |
| 3 | `load` | `docker.cli.Run` | `python /app/transform.py --step load`: staging → star schema in one transaction, 15 SQL checks before commit | any check fails → ROLLBACK, exit 1 |
| 4 | `quality_checks` | `docker.cli.Run` | `python /app/transform.py --step checks`: `sql/quality_checks.sql` on the committed tables | any check fails → exit 1 |
| 5 | `row_counts` | `io.kestra.plugin.jdbc.postgresql.Query` | counts rows in raw, staging, fact and `dim_region` | — |
| 6 | `report` | `io.kestra.plugin.core.log.Log` | writes those counts into the execution logs | — |

**Inputs:** `start_month` (default `2024-01`) and `end_month` (default `2025-12`). A manual run can choose a shorter range, e.g. one month for a quick demo.

**Trigger:** `daily`, type `io.kestra.plugin.core.trigger.Schedule`, cron `0 2 * * *` in UTC: every day at 02:00 UTC the flow re-downloads the two years and picks up events USGS added or revised.

![Schedule trigger](images/phase4/6_schedule_trigger.png)

## 2. How Kestra connects to PostgreSQL and Python

```
docker compose up -d
 ├─ postgres          our data (raw_data, analytics)            ┐
 ├─ pgadmin                                                      │ network: eq_pipeline
 ├─ kestra-postgres   Kestra's own database (flows, runs, logs)  │
 ├─ kestra            UI + scheduler + worker, port 8080         ┘
 └─ pipeline-image    builds eq_pipeline, then exits

kestra --(Docker socket)--> starts an eq_pipeline container per task, on network eq_pipeline,
                            which reaches the database at host "postgres"
```

- **Same code as by hand.** Each Docker task starts our own image `eq_pipeline` (built from `scripts/Dockerfile`), the one `docker compose run --rm ingest|transform` uses. Kestra mounts `/var/run/docker.sock` so it can start sibling containers, and `pullPolicy: NEVER` makes it use the local image.
- **Same network.** The compose network has a fixed name, `eq_pipeline`; each task joins it (`networkMode`), so the scripts find the database at host `postgres` as before.
- **No passwords in the flow.** The `kestra` service gets `ENV_POSTGRES_USER`, `ENV_POSTGRES_PASSWORD`, `ENV_POSTGRES_DB` from `.env`; the flow reads them as `{{ envs.postgres_user }}`, etc. Kestra's own login (`KESTRA_USER`, `KESTRA_PASSWORD`) and database password (`KESTRA_DB_PASSWORD`) are also in `.env`, which is git-ignored.
- **Kestra's own database** is a separate `postgres:16` container, so resetting Kestra never touches the project data.
- **Image size.** The official `kestra/kestra:latest` image is about 5 GB because it bundles every plugin; with 3 GB of RAM and about 8 GB of free disk on our laptops we build from the 250 MB `v2.0.13-slim` image and add only the two plugins the flow uses (`plugin-docker` 1.8.6, `plugin-jdbc-postgres` 3.1.3). Java memory is capped at 1 GB (`JAVA_OPTS`).
- **Flows from the repo.** Kestra starts with `--flow-path /app/flows`, where `./flows` is mounted read-only: the flow in Git is the flow Kestra runs. After editing it, run `docker compose restart kestra`.

## 3. Idempotency: why re-runs never duplicate rows

| Layer | Mechanism | Re-run result |
|---|---|---|
| `raw_data.earthquakes` | **UPSERT**: `INSERT … ON CONFLICT (id) DO UPDATE … WHERE` the incoming `updated` time is newer. A UNIQUE index on `id` guarantees one row per USGS event. | Same event → skipped (unchanged); revised event → updated in place; new event → inserted |
| `analytics.stg_earthquake` | **TRUNCATE + INSERT** in one transaction, only after the 30 pre-load checks pass | Replaced as a whole |
| Star schema (`fact_earthquake` + 4 dimensions) | **TRUNCATE + INSERT** in one transaction; the 15 SQL checks run before COMMIT | Replaced as a whole; on a failed check the old tables stay |

**Change from Phases 2–3.** Until Phase 3 the raw table was append-only (each run added a copy of every event), so two runs had left 108,930 rows for 54,465 events. Phase 4 requires that re-runs never duplicate rows, so `sql/01_raw_schema.sql` now runs a one-time migration: it keeps the latest version of each `id` (latest valid `updated`, then latest load), deletes the older copies (54,465 rows) and adds the UNIQUE index. A backup of the raw tables was taken before the migration. Each run's `raw_data.ingestion_log` rows now record `rows_inserted` (new), `rows_updated` and `rows_unchanged`.

**Proof (2026-11-28, full range 2024-01 to 2025-12):**

| Run | ingest: new / updated / unchanged | raw rows (distinct ids) | fact rows |
|---|---|---|---|
| First run after the migration | 11 / 46 / 54,419 | 54,476 (54,476) | 54,034 |
| Same flow again, minutes later | **0 / 0 / 54,476** | 54,476 (54,476) | 54,034 |
| Same flow again, after the failure test | 0 / 1 / 54,475 (USGS revised one event in between) | 54,476 (54,476) | 54,034 |

The first run found 11 events USGS had added and 46 it had revised since 18 November: exactly the case the UPSERT is for. The `report` task prints the counts at the end of every run:

```
Row counts after this run: raw=54476 (distinct events=54476), staging=54034, fact_earthquake=54034, regions=267
```

To check it yourself after a second run, in pgAdmin:

```sql
SELECT count(*) AS raw_rows, count(DISTINCT id) AS distinct_events FROM raw_data.earthquakes;
SELECT count(*) AS fact_rows FROM analytics.fact_earthquake;
```

![Successful execution](images/phase4/2_green_run_gantt.png)

![Logs of the successful execution](images/phase4/3_green_run_logs.png)

## 4. Monitoring and debugging a failure

**Test:** `sql/tests/inject_bad_row.sql` adds one impossible event (latitude 200, magnitude −1) to the raw layer; then the flow is run.

**Result:** `ingest` succeeds, `clean` turns **red**, and `load`, `quality_checks`, `row_counts` and `report` never start. The star schema keeps its 54,034 rows.

![Failed execution](images/phase4/4_failed_run_gantt.png)

**How to find the cause:**

1. **Executions** (or the flow's Executions tab): the run is marked *Failed*.
2. **Gantt** tab: the red bar shows *which* task failed (`clean`) and that the later tasks did not run.
3. **Logs** tab, filter *Log Level at or above ERROR*: the failing checks with threshold and actual value. The scripts write WARNING/ERROR lines to stderr, so Kestra shows them as ERROR:

![Error logs of the failed task](images/phase4/5_failed_run_error_logs.png)

```
ERROR | pre-load check FAIL clean: latitude in range | threshold: -90.0 to 90.0, 0 outside | actual: 1 outside
ERROR | pre-load check FAIL clean: magnitude in range | threshold: 2.5 to 10.0, 0 outside | actual: 1 outside
ERROR | PIPELINE STOPPED: pre-load checks failed: nothing was loaded
ERROR | Command failed with exit code 1
```

4. Fix the cause (here: `sql/tests/remove_test_rows.sql`), then **Execute** again (or **Restart** the failed execution from the failed task). The next run was green.

Every run, failed or not, stays in the history with its logs:

![Execution history](images/phase4/7_executions_history.png)

The history also shows the first attempts while the flow was being built (failed: the script path had to be absolute, because Kestra runs each container from its own working folder).

## 5. Running it

```bash
docker compose up -d            # starts PostgreSQL, pgAdmin, Kestra (first time: builds the images)
```

1. Open <http://localhost:8080> and log in with `KESTRA_USER` / `KESTRA_PASSWORD` from `.env`.
2. **Flows** → `main_pipeline` → **Execute** → keep the default months (about 3–4 minutes) or set one month (under a minute) → **Execute**.
3. Watch the **Gantt** tab turn green; read the counts in the **Logs** tab (`report` task).
4. Execute a second time and compare the counts (they stay the same).

The steps still run without Kestra: `docker compose run --rm ingest`, then `docker compose run --rm transform` (or `--step clean`, `--step load`, `--step checks`).

## 6. Tools and help

Kestra 2.0.13 (slim) with plugin-docker 1.8.6 and plugin-jdbc-postgres 3.1.3, PostgreSQL 16, Docker Compose. Built with help from an AI assistant (Claude); every number and screenshot above comes from running the flow on our machine.
