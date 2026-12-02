-- Phase 3: cleaned layer (star schema) and the pipeline's own logs.
-- The transform script runs this file at the start of every run. Every statement uses
-- IF NOT EXISTS, so running it again changes nothing.
--
--                    dim_date
--                       |
--   dim_region --- fact_earthquake --- dim_mag_type
--                       |
--                   dim_network
--
-- Grain of the fact table: one row per earthquake (one USGS event id), latest version only.

CREATE SCHEMA IF NOT EXISTS analytics;

-- ---------------------------------------------------------------- dimensions

-- One row per calendar day, from the first to the last day that has an earthquake.
CREATE TABLE IF NOT EXISTS analytics.dim_date (
    date_key      integer     PRIMARY KEY,                 -- YYYYMMDD, e.g. 20250729
    full_date     date        NOT NULL UNIQUE,
    year          smallint    NOT NULL,
    quarter       smallint    NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    month         smallint    NOT NULL CHECK (month BETWEEN 1 AND 12),
    month_name    text        NOT NULL,
    day_of_month  smallint    NOT NULL CHECK (day_of_month BETWEEN 1 AND 31),
    day_of_week   smallint    NOT NULL CHECK (day_of_week BETWEEN 1 AND 7),  -- ISO: 1 = Monday
    day_name      text        NOT NULL,
    is_weekend    boolean     NOT NULL
);

-- One row per region extracted from the USGS "place" text (see docs/phase3_notes.md).
CREATE TABLE IF NOT EXISTS analytics.dim_region (
    region_key    integer     PRIMARY KEY,
    region_name   text        NOT NULL UNIQUE,
    -- country = a country or territory named in the place text (e.g. Japan, Puerto Rico)
    -- region  = a sea, ridge or remote area with no country (e.g. Mid-Atlantic Ridge)
    region_type   text        NOT NULL CHECK (region_type IN ('country', 'region'))
);

-- One row per magnitude scale (mb, ml, mww, ...).
CREATE TABLE IF NOT EXISTS analytics.dim_mag_type (
    mag_type_key  integer     PRIMARY KEY,
    mag_type_code text        NOT NULL UNIQUE,
    scale_name    text        NOT NULL
);

-- One row per seismic network that contributed the event (us, ak, pr, ...).
CREATE TABLE IF NOT EXISTS analytics.dim_network (
    network_key   integer     PRIMARY KEY,
    network_code  text        NOT NULL UNIQUE
);

-- ---------------------------------------------------------------- fact

CREATE TABLE IF NOT EXISTS analytics.fact_earthquake (
    event_id          text              PRIMARY KEY,           -- USGS id
    date_key          integer           NOT NULL REFERENCES analytics.dim_date (date_key),
    region_key        integer           NOT NULL REFERENCES analytics.dim_region (region_key),
    mag_type_key      integer           NOT NULL REFERENCES analytics.dim_mag_type (mag_type_key),
    network_key       integer           NOT NULL REFERENCES analytics.dim_network (network_key),
    event_time        timestamptz       NOT NULL,              -- UTC
    latitude          double precision  NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude         double precision  NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    depth_km          double precision  NOT NULL CHECK (depth_km BETWEEN -10 AND 800),  -- negative = above sea level
    magnitude         double precision  NOT NULL CHECK (magnitude BETWEEN 2.5 AND 10),
    depth_class       text              NOT NULL CHECK (depth_class IN ('shallow', 'intermediate', 'deep')),
    mag_band          text              NOT NULL CHECK (mag_band IN ('M2.5-4.5', 'M4.5-6.0', 'M6.0+')),
    status            text              NOT NULL CHECK (status IN ('reviewed', 'automatic')),
    place             text              NOT NULL,              -- original USGS text (whitespace fixed)
    -- Optional USGS error columns: never NULL. When USGS did not report a value it is 0 and the
    -- has_* flag is false, so a 0 with flag false means "not reported", not "no error".
    mag_error             double precision  NOT NULL CHECK (mag_error >= 0),
    depth_error           double precision  NOT NULL CHECK (depth_error >= 0),
    horizontal_error      double precision  NOT NULL CHECK (horizontal_error >= 0),
    has_mag_error         boolean           NOT NULL,
    has_depth_error       boolean           NOT NULL,
    has_horizontal_error  boolean           NOT NULL,
    usgs_updated_at   timestamptz       NOT NULL,              -- version of the event we loaded
    CONSTRAINT ck_fact_mag_error_flag        CHECK (has_mag_error OR mag_error = 0),
    CONSTRAINT ck_fact_depth_error_flag      CHECK (has_depth_error OR depth_error = 0),
    CONSTRAINT ck_fact_horizontal_error_flag CHECK (has_horizontal_error OR horizontal_error = 0)
);

-- Indexes on the foreign keys (used by every JOIN) and on time (used by monthly analysis).
CREATE INDEX IF NOT EXISTS ix_fact_date       ON analytics.fact_earthquake (date_key);
CREATE INDEX IF NOT EXISTS ix_fact_region     ON analytics.fact_earthquake (region_key);
CREATE INDEX IF NOT EXISTS ix_fact_mag_type   ON analytics.fact_earthquake (mag_type_key);
CREATE INDEX IF NOT EXISTS ix_fact_network    ON analytics.fact_earthquake (network_key);
CREATE INDEX IF NOT EXISTS ix_fact_event_time ON analytics.fact_earthquake (event_time);
CREATE INDEX IF NOT EXISTS ix_fact_magnitude  ON analytics.fact_earthquake (magnitude);

-- ---------------------------------------------------------------- staging (Phase 4)

-- Cleaned rows that passed the pre-load checks, written by the "clean" step and read by the
-- "load" step. Replaced as a whole on every run (TRUNCATE + INSERT), so it never holds duplicates.
CREATE TABLE IF NOT EXISTS analytics.stg_earthquake (
    event_id          text              PRIMARY KEY,
    event_time        timestamptz       NOT NULL,
    latitude          double precision  NOT NULL,
    longitude         double precision  NOT NULL,
    depth_km          double precision  NOT NULL,
    magnitude         double precision  NOT NULL,
    mag_type          text              NOT NULL,
    network           text              NOT NULL,
    status            text              NOT NULL,
    place             text              NOT NULL,
    region_name       text              NOT NULL,
    region_type       text              NOT NULL,
    depth_class       text              NOT NULL,
    mag_band          text              NOT NULL,
    mag_error             double precision  NOT NULL,
    depth_error           double precision  NOT NULL,
    horizontal_error      double precision  NOT NULL,
    has_mag_error         boolean           NOT NULL,
    has_depth_error       boolean           NOT NULL,
    has_horizontal_error  boolean           NOT NULL,
    usgs_updated_at   timestamptz       NOT NULL,
    staged_at         timestamptz       NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------- migration: no NULL error values
-- Tables created before this change allowed NULL in the error columns and had no has_* flags.
-- This block runs once: it adds the flags, turns each NULL into 0 with flag false, then makes
-- every column NOT NULL and adds the flag constraints. Existing rows are kept.
DO $$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['fact_earthquake', 'stg_earthquake'] LOOP
        IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_schema = 'analytics' AND table_name = t
                         AND column_name = 'has_mag_error') THEN
            EXECUTE format('ALTER TABLE analytics.%I
                              ADD COLUMN has_mag_error boolean,
                              ADD COLUMN has_depth_error boolean,
                              ADD COLUMN has_horizontal_error boolean', t);
            EXECUTE format('UPDATE analytics.%I SET
                              has_mag_error        = mag_error IS NOT NULL,
                              has_depth_error      = depth_error IS NOT NULL,
                              has_horizontal_error = horizontal_error IS NOT NULL,
                              mag_error        = coalesce(mag_error, 0),
                              depth_error      = coalesce(depth_error, 0),
                              horizontal_error = coalesce(horizontal_error, 0)', t);
            EXECUTE format('ALTER TABLE analytics.%I
                              ALTER COLUMN mag_error SET NOT NULL,
                              ALTER COLUMN depth_error SET NOT NULL,
                              ALTER COLUMN horizontal_error SET NOT NULL,
                              ALTER COLUMN has_mag_error SET NOT NULL,
                              ALTER COLUMN has_depth_error SET NOT NULL,
                              ALTER COLUMN has_horizontal_error SET NOT NULL', t);
            IF t = 'fact_earthquake' THEN
                ALTER TABLE analytics.fact_earthquake
                    ADD CONSTRAINT ck_fact_mag_error_flag        CHECK (has_mag_error OR mag_error = 0),
                    ADD CONSTRAINT ck_fact_depth_error_flag      CHECK (has_depth_error OR depth_error = 0),
                    ADD CONSTRAINT ck_fact_horizontal_error_flag CHECK (has_horizontal_error OR horizontal_error = 0);
            END IF;
        END IF;
    END LOOP;
END $$;

-- ---------------------------------------------------------------- pipeline logs

-- One row per cleaning rule per run: how many rows each rule touched.
CREATE TABLE IF NOT EXISTS analytics.cleaning_log (
    log_id        bigserial   PRIMARY KEY,
    run_id        uuid        NOT NULL,
    step          smallint    NOT NULL,
    rule          text        NOT NULL,
    rows_before   integer     NOT NULL,
    rows_after    integer     NOT NULL,
    rows_affected integer     NOT NULL,   -- rows removed, or values changed for non-filtering rules
    note          text,
    logged_at     timestamptz NOT NULL DEFAULT now()
);

-- One row per quality check per run (pre-load checks in Python, post-load checks in SQL).
CREATE TABLE IF NOT EXISTS analytics.quality_log (
    log_id        bigserial   PRIMARY KEY,
    run_id        uuid        NOT NULL,
    stage         text        NOT NULL CHECK (stage IN ('pre-load', 'post-load')),
    check_name    text        NOT NULL,
    threshold     text        NOT NULL,
    actual        text        NOT NULL,
    passed        boolean     NOT NULL,
    checked_at    timestamptz NOT NULL DEFAULT now()
);
