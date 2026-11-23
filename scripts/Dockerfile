# One image for the pipeline jobs: ingestion (Phase 2) and cleaning/loading (Phase 3).
# Built from the repository root (see docker-compose.yml), so it can copy both scripts/ and sql/.

FROM python:3.12-slim

# Print logs immediately (no buffering) and do not write .pyc files
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install libraries first: Docker caches this layer, so editing a script does not reinstall them
COPY scripts/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scripts/*.py ./
COPY sql/ sql/

# Default job: ingestion. The "transform" service in docker-compose.yml overrides this with
# transform.py. Arguments after "docker compose run --rm <service>" are passed to the script.
ENTRYPOINT ["python", "ingest.py"]
