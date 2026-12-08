# Global Earthquake Data Pipeline

An end-to-end data pipeline over the [USGS earthquake catalog](https://earthquake.usgs.gov/fdsnws/event/1/) (2024–2025, magnitude 2.5+): Python ingestion → PostgreSQL → Kestra orchestration → dashboard.

**Questions it answers**
1. Which regions record the most magnitude 4.5+ earthquakes, and which produce the strongest events?
2. How does the share of shallow, intermediate and deep earthquakes differ across regions and magnitude bands?
3. Which regions changed the most in magnitude 4.5+ activity between 2024 and 2025, and which months show unusual spikes?

The full proposal is in [`docs/Phase1_Proposal.pdf`](docs/Phase1_Proposal.pdf); column definitions are in [`docs/data_dictionary.md`](docs/data_dictionary.md); the storage decision, bonus plan and known risks are in [`docs/ROADMAP.md`](docs/ROADMAP.md).

**Final presentation (non-technical, Phase 5):** [PDF](docs/presentation/Final_Presentation_When_the_Earth_Shakes.pdf) · [PowerPoint](docs/presentation/Final_Presentation_When_the_Earth_Shakes.pptx), 14 slides with speaker notes, one part per team member.  
**Technical presentation (Phases 1–4):** [PDF](docs/presentation/Earthquake_Pipeline_Presentation.pdf) · [PowerPoint](docs/presentation/Earthquake_Pipeline_Presentation.pptx), 19 slides with speaker notes.

## Architecture

![Pipeline architecture](docs/architecture.png)

## Repository structure

```
├── docs/              # proposal, architecture diagram, data dictionary, phase notes, presentation/
├── scripts/           # ingest.py (Phase 2); transform.py, cleaning.py, quality.py (Phase 3); Dockerfile
├── sql/               # 01-02 raw layer, 03-05 star schema / views / JOIN queries, quality_checks.sql
│   └── tests/         # bad-data scenarios for the quality checks
├── tests/             # pytest unit tests: cleaning rules and checks, dashboard calculations
├── flows/             # main_pipeline.yaml: the Kestra flow (Phase 4)
├── kestra/            # Dockerfile of our Kestra image (slim + 2 plugins)
├── dashboard/         # Streamlit dashboard (Phase 5): app.py, charts.py, metrics.py, data.py, Dockerfile
├── logs/              # run logs (created on the first run, git-ignored)
├── DATA_QUALITY.md    # every quality rule, threshold, failure behaviour and test log
├── docker-compose.yml
├── .dockerignore
├── .env.example
├── .gitignore
└── README.md
```

| Phase | Status | Notes |
|---|---|---|
| 1. Proposal & setup | Done | [`docs/Phase1_Proposal.pdf`](docs/Phase1_Proposal.pdf) |
| 2. Ingestion | Done | [`docs/PHASE2_INGESTION.md`](docs/PHASE2_INGESTION.md) |
| 3. Cleaning, modeling & data quality | Done | [`docs/phase3_notes.md`](docs/phase3_notes.md), [`DATA_QUALITY.md`](DATA_QUALITY.md) |
| 4. Orchestration with Kestra | Done | [`docs/phase4_notes.md`](docs/phase4_notes.md) |
| 5. Dashboard | Done | [`docs/phase5_notes.md`](docs/phase5_notes.md) |

## Run it

**Requirements:** Docker Desktop (on Windows, with WSL 2). Check with `docker compose version`.

1. Create your `.env` from the template and set your own passwords:
   ```bash
   cp .env.example .env          # Windows PowerShell: copy .env.example .env
   ```
2. Start the containers in the background (the first time this also builds our pipeline image and our Kestra image, a few minutes):
   ```bash
   docker compose up -d
   ```
3. Check they are running (`eq_postgres` should show `healthy`; `eq_kestra` takes about a minute to be ready):
   ```bash
   docker compose ps
   ```
4. Open pgAdmin at <http://localhost:5050> and log in with `PGADMIN_EMAIL` / `PGADMIN_PASSWORD` from `.env`.
5. Register the database: **Add New Server** →
   - General → Name: `earthquakes`
   - Connection → Host name: **`postgres`**, Port: `5432`, Username: `POSTGRES_USER`, Password: `POSTGRES_PASSWORD`

   Use `postgres`, not `localhost`: pgAdmin runs in its own container, where `localhost` means the pgAdmin container itself. Containers on the same Docker network reach each other by service name.

## Load the data (Phase 2)

The ingestion script runs in its own container (service `ingest`). It is a one-off job, so `docker compose up -d` does not start it; run it yourself:

```bash
docker compose run --rm ingest
```

It loads all 24 months (2024-01 to 2025-12, magnitude 2.5+, about 54,000 events, 1–2 minutes). To load other months:

```bash
docker compose run --rm ingest --start 2025-07 --end 2025-07
```

`--rm` deletes the finished container; the data stays in PostgreSQL. After changing `scripts/ingest.py`, rebuild with `docker compose build ingest`.

Check the result in pgAdmin (Query Tool on the `earthquakes` database):

```sql
SELECT count(*) FROM raw_data.earthquakes;                       -- rows loaded
SELECT * FROM raw_data.ingestion_log ORDER BY log_id DESC;       -- one row per month requested
```

Since Phase 4 the raw table holds one row per USGS event: ingestion UPSERTs on `id` and replaces a row only when USGS sends a newer version, so running it again never duplicates an event (the log prints new / updated / unchanged counts). The full data profile is in [`sql/02_raw_profiling.sql`](sql/02_raw_profiling.sql); design and findings are in [`docs/PHASE2_INGESTION.md`](docs/PHASE2_INGESTION.md).

## Clean and load (Phase 3)

The `transform` job reads the raw layer, cleans it, checks it, and loads the star schema in the `analytics` schema (`fact_earthquake` + `dim_date`, `dim_region`, `dim_mag_type`, `dim_network`) and three views:

```bash
docker compose run --rm transform
```

It ends with `finished: clean … rows loaded` (exit code 0). If any data quality check fails it prints `PIPELINE STOPPED` and exits with code 1; nothing bad is loaded. Running it again replaces the tables with the same result (no duplicates). One step at a time (this is how Kestra runs it):

```bash
docker compose run --rm transform --step clean     # cleaning + 36 pre-load checks -> analytics.stg_earthquake
docker compose run --rm transform --step load      # staging -> star schema, 15 SQL checks before commit
docker compose run --rm transform --step checks    # post-load SQL checks only
```

Check the result in pgAdmin:

```sql
SELECT count(*) FROM analytics.fact_earthquake;                                   -- clean earthquakes
SELECT * FROM analytics.cleaning_log ORDER BY log_id DESC LIMIT 7;                -- rows before/after each rule
SELECT * FROM analytics.vw_region_strength ORDER BY quakes_m45_plus DESC;         -- question 1
```

Open and run [`sql/quality_checks.sql`](sql/quality_checks.sql) to see every post-load check, and [`sql/05_analysis_queries.sql`](sql/05_analysis_queries.sql) for the JOIN queries. Test the checks with bad data using the files in [`sql/tests/`](sql/tests) (steps in each file). Cleaning rules, schema and results: [`docs/phase3_notes.md`](docs/phase3_notes.md); quality rules and logs: [`DATA_QUALITY.md`](DATA_QUALITY.md).

After changing a script, rebuild the image: `docker compose build transform`. Unit tests:

```bash
docker compose run --rm -v ./tests:/app/tests --entrypoint python transform -m pytest tests -q
```

## Orchestrate with Kestra (Phase 4)

Kestra starts with `docker compose up -d` and runs [`flows/main_pipeline.yaml`](flows/main_pipeline.yaml): **ingest → clean → load → quality_checks → row_counts → report**, daily at 02:00 UTC. Each step starts our `eq_pipeline` image on the `eq_pipeline` network, so it runs exactly the code above.

1. Open <http://localhost:8080> and log in with `KESTRA_USER` / `KESTRA_PASSWORD` from `.env`.
2. **Flows** → `main_pipeline` → **Execute**. Keep the default months (2024-01 to 2025-12, about 3–4 minutes) or choose one month for a quick run.
3. The **Gantt** tab shows each task turn green; the **Logs** tab shows every line the scripts print, and the `report` task prints the row counts.
4. Execute again: the counts stay the same (ingest reports `0 new, 0 updated`), because every load is idempotent.

If a task fails, its bar turns red and the tasks after it do not run; filter the **Logs** tab on *ERROR* to see why. Try it with `sql/tests/inject_bad_row.sql` (the `clean` task fails) and undo it with `sql/tests/remove_test_rows.sql`.

Kestra loads the flow from `flows/` when it starts: after editing the flow, run `docker compose restart kestra`. Flow structure, scheduling, idempotency and screenshots: [`docs/phase4_notes.md`](docs/phase4_notes.md).

## Dashboard (Phase 5)

The dashboard starts with `docker compose up -d`. Open **<http://localhost:8501>** (no login).

![Dashboard overview](docs/images/phase5/1_overview.png)

- **Overview:** world map of the earthquakes (colour = depth, size = magnitude) and the key finding for each question.
- **Where · How deep · When:** one tab per project question. **The data:** what the pipeline did before any chart was drawn.
- The sidebar filters (year, magnitude, depth, regions) apply to every number and chart. Picking a region zooms the map to it.
- It reads the database read-only and works without internet (map outline and fonts ship with it).
- After a Kestra run, press **Reload data** in the sidebar (otherwise data is cached for 10 minutes).

After editing the dashboard: `docker compose up -d --build dashboard`. Unit tests for its calculations:

```bash
docker compose run --rm --no-deps -v ./tests:/app/tests --entrypoint python dashboard -m pytest tests/test_dashboard_metrics.py -q
```

Design, data source and screenshots of every tab: [`docs/phase5_notes.md`](docs/phase5_notes.md).

## Stop it

```bash
docker compose down        # stops containers; data (and Kestra history) stays in the volumes
docker compose down -v     # stops containers AND deletes all data
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `port is already allocated` on 5432 | A local PostgreSQL is running. Stop it, or set `POSTGRES_PORT=5433` in `.env` |
| pgAdmin cannot connect | Host name must be `postgres`, not `localhost` |
| Dashboard says it cannot read the data | Run `main_pipeline` once in Kestra, then press **Reload data**; check `docker compose logs dashboard` |
| Port 8501 is taken | Set `DASHBOARD_PORT=8502` in `.env` and open <http://localhost:8502> |
| pgAdmin login fails after changing `.env` | The first login is stored in the volume; run `docker compose down -v` and start again |
| `could not translate host name "postgres"` when running `python scripts/ingest.py` | Run it through Docker (`docker compose run --rm ingest`); the name `postgres` only exists on the Docker network |
| Transform prints `PIPELINE STOPPED` | A quality check failed: the ERROR lines above it name the check, its threshold and the actual value; see [`DATA_QUALITY.md`](DATA_QUALITY.md). If you ran a file from `sql/tests/`, run its undo step |
| Kestra page does not open at <http://localhost:8080> | It needs about a minute after `docker compose up -d`; check `docker compose logs kestra`. If port 8080 is taken, set `KESTRA_PORT=8081` in `.env` |
| A Kestra task fails because the image `eq_pipeline` is missing | Build it: `docker compose build pipeline-image` |
| Docker or Kestra is slow / stops | Kestra needs about 1 GB of RAM: give Docker Desktop at least 3 GB (Settings → Resources) |
| Ingestion stops with `FAILED` | Read the error line and `raw_data.ingestion_log.error_message`; months loaded before it are kept, so re-run only the missing months with `--start` / `--end` |

## Team

| Member | Student ID |
|---|---|
| Mohamed Soliman Dawood | 692300119 |
| Louay Ayman | 692300075 |
| Abdelrahman Hossam | 692300071 |
| Ahmed Mamdouh | 692300440 |
| Youssef Mahmoud | 692300116 |
