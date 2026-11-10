# Roadmap: Storage, Bonus Plan and Known Risks

## 1. Where the data is stored

| Layer | Where | What it holds |
|---|---|---|
| Core | PostgreSQL in Docker (local, volume `pgdata`) | `raw_data` (untouched API rows) and `analytics` (star schema + views). This is the source of truth. |
| Cloud (bonus) | Google BigQuery (GCP) | A copy of the cleaned star schema, loaded by Kestra after each run, for the cloud dashboard |

- **Why GCP, not AWS:** BigQuery is named in the project brief as an allowed bonus; other providers need instructor approval.
- **BigQuery sandbox:** free, no credit card; 10 GiB storage, 1 TiB of queries per month; tables expire after 60 days; no DML (no `UPDATE` / `MERGE`).

## 2. Bonus plan

The core pipeline comes first in every phase. Bonus work starts only once the core works and must never replace a core deliverable.

| Bonus | Phase | How we do it |
|---|---|---|
| Incremental loading | 5 | Each run requests only events changed since the last successful run (API `updatedafter`) and UPSERTs on `event_id`. |
| dbt | 3–4 | Star schema and analytical views as dbt models; tests `unique`, `not_null`, `relationships`, `accepted_values`. `sql/schema.sql` still defines primary keys, foreign keys and constraints. Kestra runs `dbt build`. |
| Cloud warehouse (BigQuery) | 5–6 | Kestra loads the star schema tables into BigQuery (full reload each run, because the sandbox has no DML). Looker Studio dashboard reads BigQuery. |
| Kafka streaming | after 4 | A producer polls the USGS real-time feed (`all_hour`, updated every minute) and publishes new events to a Kafka topic; a consumer writes them into `raw_data`, UPSERTing on `id`. |
| Spark | 5–6 | Spark Structured Streaming reads the Kafka topic and computes live counts per region in 10-minute event-time windows. Spark is not used for batch cleaning: 54k rows do not justify it, Pandas is enough. |

**Keeping the core light:** bonus services (Kafka, Spark, dbt) go into a Docker Compose profile:

```bash
docker compose up -d                    # core only: PostgreSQL, pgAdmin, Kestra
docker compose --profile bonus up -d    # core + all bonus services
```

## 3. Known risks and how we handle them

| Risk | Mitigation |
|---|---|
| Windows line endings (CRLF) break shell scripts inside Linux containers | `.gitattributes` forces LF for all text files |
| Secrets leaking to the public repo | `.env` and `secrets/` are git-ignored; Kestra flows use Kestra secrets; dbt `profiles.yml` reads env vars only |
| USGS revises events, so pulls on different days give different counts | Demo from one machine; record the date of the last pull; UPSERT keeps one row per event |
| Time zones | Everything is stored and grouped in UTC, and documented as such |
| API returns at most 20,000 events per request | Request one month at a time; retry with backoff; log HTTP status codes |
| Port 5432 already used by a local PostgreSQL | Change `POSTGRES_PORT` in `.env` |
| Docker Desktop memory limit (about 2.8 GB on one laptop) | Raise it in Docker Desktop settings; run bonus services only through the profile |
| Kestra needs access to the Docker socket to run our Python container | Test it early in Phase 5, not on the deadline |
| Looker Studio is a web service and cannot reach PostgreSQL on `localhost` | Looker Studio reads BigQuery; Power BI or Metabase can read local PostgreSQL |
| BigQuery sandbox tables expire after 60 days | Reload before the final demo |
| The Kafka feed repeats the same events every minute | Deduplicate on `id`; use the M1.0+ feed for the demo so new events keep arriving |
| Three people pushing to `main` | `git pull` before every `git push`, or work on branches |
