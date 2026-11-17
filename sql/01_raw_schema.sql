-- Phase 2: raw layer.
-- The ingestion script runs this file at the start of every run. Every statement uses
-- IF NOT EXISTS, so running it again changes nothing and never deletes data.

CREATE SCHEMA IF NOT EXISTS raw_data;

-- One row per event per ingestion run, exactly as the USGS API returned it.
-- All 22 API columns are stored as text: no type casting or cleaning happens here (that is
-- Phase 3). The only change is that an empty CSV field is stored as NULL.
-- Column names are the API names in lower case (PostgreSQL folds unquoted names to lower case).
-- The table is append-only: running the ingestion twice stores the events twice, each copy
-- tagged with its own run_id and ingested_at. Phase 3 keeps one row per id (latest "updated").
CREATE TABLE IF NOT EXISTS raw_data.earthquakes (
    time             text,
    latitude         text,
    longitude        text,
    depth            text,
    mag              text,
    magtype          text,
    nst              text,
    gap              text,
    dmin             text,
    rms              text,
    net              text,
    id               text,
    updated          text,
    place            text,
    type             text,
    horizontalerror  text,
    deptherror       text,
    magerror         text,
    magnst           text,
    status           text,
    locationsource   text,
    magsource        text,
    -- lineage columns added by the pipeline
    ingested_at      timestamptz NOT NULL DEFAULT now(),  -- when this row was loaded (UTC)
    source_url       text        NOT NULL,                -- the exact API request that returned it
    run_id           uuid        NOT NULL                 -- the ingestion run that loaded it
);

-- Phase 3 groups by id to keep the latest version of each event.
CREATE INDEX IF NOT EXISTS ix_raw_earthquakes_id     ON raw_data.earthquakes (id);
CREATE INDEX IF NOT EXISTS ix_raw_earthquakes_run_id ON raw_data.earthquakes (run_id);

-- One row per month requested: the audit trail of every API call.
CREATE TABLE IF NOT EXISTS raw_data.ingestion_log (
    log_id           bigserial   PRIMARY KEY,
    run_id           uuid        NOT NULL,
    month            date        NOT NULL,  -- first day of the month requested
    source_url       text        NOT NULL,
    http_status      integer,               -- NULL if the API could not be reached at all
    attempts         integer     NOT NULL,  -- 1 = first try worked; more = retries happened
    expected_rows    integer,               -- what the API /count endpoint said for this month
    rows_received    integer,               -- data rows in the CSV the API returned
    rows_inserted    integer,               -- rows written to raw_data.earthquakes
    duration_seconds numeric(8, 2),
    status           text        NOT NULL CHECK (status IN ('success', 'failed')),
    error_message    text,
    started_at       timestamptz NOT NULL,
    finished_at      timestamptz NOT NULL
);
