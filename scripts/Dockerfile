# Image for the ingestion script (Phase 2).
# Built from the repository root (see docker-compose.yml), so it can copy both scripts/ and sql/.

FROM python:3.12-slim

# Print logs immediately (no buffering) and do not write .pyc files
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install libraries first: Docker caches this layer, so editing ingest.py does not reinstall them
COPY scripts/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scripts/ingest.py .
COPY sql/01_raw_schema.sql sql/

# Arguments after "docker compose run --rm ingest" are passed to the script, e.g. --start 2025-07
ENTRYPOINT ["python", "ingest.py"]
