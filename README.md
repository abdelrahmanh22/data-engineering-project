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
├── docs/              # proposal, architecture diagram, data dictionary
├── scripts/           # ingestion and cleaning code (Phase 2+)
├── sql/               # schemas (DDL), quality checks, views
├── flows/             # Kestra YAML flows (Phase 5)
├── docker-compose.yml
├── .env.example
├── .gitignore
└── README.md
```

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

## Team

| Member | Student ID |
|---|---|
| Mohamed Soliman Dawood | 692300119 |
| Louay Ayman | 692300075 |
| Abdelrahman Hossam | 692300071 |
| Ahmed Mamdouh | 692300440 |
| Youssef Mahmoud | 692300116 |
