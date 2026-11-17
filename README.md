# Global Earthquake Data Pipeline

An end-to-end data pipeline over the [USGS earthquake catalog](https://earthquake.usgs.gov/fdsnws/event/1/) (2024–2025, magnitude 2.5+): Python ingestion → PostgreSQL → Kestra orchestration → dashboard.

**Questions it answers**
1. Which regions record the most magnitude 4.5+ earthquakes, and which produce the strongest events?
2. How does the share of shallow, intermediate and deep earthquakes differ across regions and magnitude bands?
3. Which regions changed the most in magnitude 4.5+ activity between 2024 and 2025, and which months show unusual spikes?

The full proposal is in [`docs/Phase1_Proposal.pdf`](docs/Phase1_Proposal.pdf); column definitions are in [`docs/data_dictionary.md`](docs/data_dictionary.md); the storage decision, bonus plan and known risks are in [`docs/ROADMAP.md`](docs/ROADMAP.md).

## Architecture

![Pipeline architecture](docs/architecture.png)

## Repository structure

```
├── docs/              # proposal, architecture diagram, data dictionary, phase notes
├── scripts/           # ingest.py, its Dockerfile and requirements (cleaning code from Phase 3)
├── sql/               # 01_raw_schema.sql, 02_raw_profiling.sql (star schema, checks, views later)
├── flows/             # Kestra YAML flows (Phase 5)
├── logs/              # ingestion run logs (created on the first run, git-ignored)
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

## Run it

**Requirements:** Docker Desktop (on Windows, with WSL 2). Check with `docker compose version`.

1. Create your `.env` from the template and set your own passwords:
   ```bash
   cp .env.example .env          # Windows PowerShell: copy .env.example .env
   ```
2. Start the containers in the background:
   ```bash
   docker compose up -d
   ```
3. Check both are running (`eq_postgres` should show `healthy`):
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

The first run builds the image, then loads all 24 months (2024-01 to 2025-12, magnitude 2.5+, about 54,000 rows, under a minute). To load other months:

```bash
docker compose run --rm ingest --start 2025-07 --end 2025-07
```

`--rm` deletes the finished container; the data stays in PostgreSQL. After changing `scripts/ingest.py`, rebuild with `docker compose build ingest`.

Check the result in pgAdmin (Query Tool on the `earthquakes` database):

```sql
SELECT count(*) FROM raw_data.earthquakes;                       -- rows loaded
SELECT * FROM raw_data.ingestion_log ORDER BY log_id DESC;       -- one row per month requested
```

The raw table is append-only: each run adds a new copy of every event it loads, tagged with its own `run_id`. The full data profile is in [`sql/02_raw_profiling.sql`](sql/02_raw_profiling.sql); design and findings are in [`docs/PHASE2_INGESTION.md`](docs/PHASE2_INGESTION.md).

## Stop it

```bash
docker compose down        # stops containers; data stays in the pgdata volume
docker compose down -v     # stops containers AND deletes all data
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `port is already allocated` on 5432 | A local PostgreSQL is running. Stop it, or set `POSTGRES_PORT=5433` in `.env` |
| pgAdmin cannot connect | Host name must be `postgres`, not `localhost` |
| pgAdmin login fails after changing `.env` | The first login is stored in the volume; run `docker compose down -v` and start again |
| `could not translate host name "postgres"` when running `python scripts/ingest.py` | Run it through Docker (`docker compose run --rm ingest`); the name `postgres` only exists on the Docker network |
| Ingestion stops with `FAILED` | Read the error line and `raw_data.ingestion_log.error_message`; months loaded before it are kept, so re-run only the missing months with `--start` / `--end` |

## Team

| Member | Student ID |
|---|---|
| Mohamed Soliman Dawood | 692300119 |
| Louay Ayman | 692300075 |
| Abdelrahman Hossam | 692300071 |
| Ahmed Mamdouh | 692300440 |
| Youssef Mahmoud | 692300116 |
