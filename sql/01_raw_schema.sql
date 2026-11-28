-- Raw layer (Phase 2, made idempotent in Phase 4).
-- The ingestion script runs this file at the start of every run. Every statement uses
-- IF NOT EXISTS (or checks first), so running it again changes nothing.

CREATE SCHEMA IF NOT EXISTS raw_data;

-- One row per USGS event, exactly as the API returned it (latest version).
-- All 22 API columns are stored as text: no type casting or cleaning happens here (that is
-- Phase 3). The only change is that an empty CSV field is stored as NULL.
-- Column names are the API names in lower case (PostgreSQL folds unquoted names to lower case).
-- Idempotent since Phase 4: ingestion UPSERTs on id (INSERT ... ON CONFLICT (id) DO UPDATE),
-- replacing a row only when USGS sends a newer "updated" time. Running the ingestion twice
-- never creates a second copy of an event. run_id / ingested_at / source_url show which run
-- wrote the version that is stored.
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

CREATE INDEX IF NOT EXISTS ix_raw_earthquakes_run_id ON raw_data.earthquakes (run_id);

-- One-time migration (Phase 4): until Phase 3 the table was append-only, so an event could be
-- stored once per run. Keep only the latest version of each id (latest valid "updated", then
-- latest load), then add the UNIQUE index that ON CONFLICT (id) needs. Skipped once the index exists.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_indexes
                   WHERE schemaname = 'raw_data' AND indexname = 'ux_raw_earthquakes_id') THEN
        DELETE FROM raw_data.earthquakes r
        USING (
            SELECT ctid,
                   row_number() OVER (
                       PARTITION BY id
                       ORDER BY CASE WHEN pg_input_is_valid(updated, 'timestamptz')
                                     THEN updated::timestamptz END DESC NULLS LAST,
                                ingested_at DESC) AS version_rank
            FROM raw_data.earthquakes
        ) older
        WHERE r.ctid = older.ctid AND older.version_rank > 1;
        CREATE UNIQUE INDEX ux_raw_earthquakes_id ON raw_data.earthquakes (id);
        DROP INDEX IF EXISTS raw_data.ix_raw_earthquakes_id;   -- replaced by the unique index
    END IF;
END $$;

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
    rows_inserted    integer,               -- new events added to raw_data.earthquakes
    duration_seconds numeric(8, 2),
    status           text        NOT NULL CHECK (status IN ('success', 'failed')),
    error_message    text,
    started_at       timestamptz NOT NULL,
    finished_at      timestamptz NOT NULL
);

-- Phase 4 (UPSERT): what happened to the rows that were already stored.
ALTER TABLE raw_data.ingestion_log ADD COLUMN IF NOT EXISTS rows_updated   integer;  -- USGS sent a newer version
ALTER TABLE raw_data.ingestion_log ADD COLUMN IF NOT EXISTS rows_unchanged integer;  -- same version as stored, skipped
