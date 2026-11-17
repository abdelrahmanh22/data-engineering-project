-- Phase 2: profiling of the raw layer.
-- Run the whole file in one session (pgAdmin Query Tool, or
--   docker exec -i eq_postgres psql -U <user> -d earthquakes < sql/02_raw_profiling.sql).
-- It only reads data; the temporary view disappears when the session ends.

-- Raw is append-only, so an event loaded by two runs appears twice. For profiling the data
-- itself we look at the most recent copy of each event.
CREATE OR REPLACE TEMP VIEW latest AS
SELECT DISTINCT ON (id) *
FROM raw_data.earthquakes
ORDER BY id, ingested_at DESC;

-- 1. Ingestion runs: what each run loaded and how the API answered
SELECT run_id,
       min(month)                   AS first_month,
       max(month)                   AS last_month,
       count(*)                     AS months,
       count(*) FILTER (WHERE status = 'success') AS months_ok,
       sum(rows_inserted)           AS rows_inserted,
       string_agg(DISTINCT http_status::text, ', ') AS http_statuses,
       sum(duration_seconds)        AS seconds
FROM raw_data.ingestion_log
GROUP BY run_id
ORDER BY min(started_at);

-- 2. Row counts and duplicates
SELECT (SELECT count(*) FROM raw_data.earthquakes)              AS raw_rows,
       (SELECT count(DISTINCT run_id) FROM raw_data.earthquakes) AS runs,
       (SELECT count(*) FROM latest)                            AS distinct_events,
       (SELECT count(*) FROM raw_data.earthquakes WHERE id IS NULL) AS rows_without_id;

-- 2b. The same id more than once inside ONE run (would mean overlapping month requests)
SELECT run_id, id, count(*)
FROM raw_data.earthquakes
GROUP BY run_id, id
HAVING count(*) > 1;

-- 3. Missing values (empty in the API = NULL here), per column
SELECT col, missing, round(100.0 * missing / total, 2) AS pct
FROM (SELECT count(*) AS total,
             count(*) - count(time) AS time, count(*) - count(latitude) AS latitude,
             count(*) - count(longitude) AS longitude, count(*) - count(depth) AS depth,
             count(*) - count(mag) AS mag, count(*) - count(magtype) AS magtype,
             count(*) - count(nst) AS nst, count(*) - count(gap) AS gap,
             count(*) - count(dmin) AS dmin, count(*) - count(rms) AS rms,
             count(*) - count(net) AS net, count(*) - count(id) AS id,
             count(*) - count(updated) AS updated, count(*) - count(place) AS place,
             count(*) - count(type) AS type, count(*) - count(horizontalerror) AS horizontalerror,
             count(*) - count(deptherror) AS deptherror, count(*) - count(magerror) AS magerror,
             count(*) - count(magnst) AS magnst, count(*) - count(status) AS status,
             count(*) - count(locationsource) AS locationsource, count(*) - count(magsource) AS magsource
      FROM latest) c
CROSS JOIN LATERAL (VALUES
    ('time', c.time), ('latitude', c.latitude), ('longitude', c.longitude), ('depth', c.depth),
    ('mag', c.mag), ('magtype', c.magtype), ('nst', c.nst), ('gap', c.gap), ('dmin', c.dmin),
    ('rms', c.rms), ('net', c.net), ('id', c.id), ('updated', c.updated), ('place', c.place),
    ('type', c.type), ('horizontalerror', c.horizontalerror), ('deptherror', c.deptherror),
    ('magerror', c.magerror), ('magnst', c.magnst), ('status', c.status),
    ('locationsource', c.locationsource), ('magsource', c.magsource)
) AS v(col, missing)
ORDER BY missing DESC, col;

-- 4. Types: everything is text in raw. Can each value be cast to the type Phase 3 will use?
--    (pg_input_is_valid needs PostgreSQL 16+.)
SELECT count(*) FILTER (WHERE NOT pg_input_is_valid(time, 'timestamptz'))    AS bad_time,
       count(*) FILTER (WHERE NOT pg_input_is_valid(updated, 'timestamptz')) AS bad_updated,
       count(*) FILTER (WHERE NOT pg_input_is_valid(latitude, 'numeric'))    AS bad_latitude,
       count(*) FILTER (WHERE NOT pg_input_is_valid(longitude, 'numeric'))   AS bad_longitude,
       count(*) FILTER (WHERE NOT pg_input_is_valid(depth, 'numeric'))       AS bad_depth,
       count(*) FILTER (WHERE NOT pg_input_is_valid(mag, 'numeric'))         AS bad_mag,
       count(*) FILTER (WHERE NOT pg_input_is_valid(nst, 'integer'))         AS bad_nst,
       count(*) FILTER (WHERE NOT pg_input_is_valid(magnst, 'integer'))      AS bad_magnst
FROM latest;

-- 5. Ranges (on the values that cast)
SELECT min(time::timestamptz)      AS first_event,
       max(time::timestamptz)      AS last_event,
       min(latitude::numeric)      AS min_lat,  max(latitude::numeric)  AS max_lat,
       min(longitude::numeric)     AS min_lon,  max(longitude::numeric) AS max_lon,
       min(depth::numeric)         AS min_depth_km, max(depth::numeric) AS max_depth_km,
       count(*) FILTER (WHERE depth::numeric < 0) AS negative_depth,
       min(mag::numeric)           AS min_mag,  max(mag::numeric)      AS max_mag,
       count(*) FILTER (WHERE mag::numeric < 2.5) AS below_2_5,
       min(updated::timestamptz)   AS first_update, max(updated::timestamptz) AS last_update
FROM latest;

-- 6. Categories
SELECT 'type' AS col, type AS value, count(*) FROM latest GROUP BY type
UNION ALL
SELECT 'status', status, count(*) FROM latest GROUP BY status
ORDER BY col, count DESC;

SELECT magtype, count(*) FROM latest GROUP BY magtype ORDER BY count(*) DESC;

SELECT net, count(*) FROM latest GROUP BY net ORDER BY count(*) DESC;

-- 7. Revisions: how long after the event USGS last changed it
SELECT width_bucket(EXTRACT(epoch FROM updated::timestamptz - time::timestamptz) / 86400,
                    ARRAY[1, 7, 30, 365]) AS bucket,
       CASE width_bucket(EXTRACT(epoch FROM updated::timestamptz - time::timestamptz) / 86400,
                         ARRAY[1, 7, 30, 365])
            WHEN 0 THEN '< 1 day' WHEN 1 THEN '1-7 days' WHEN 2 THEN '7-30 days'
            WHEN 3 THEN '30-365 days' ELSE '> 1 year' END AS last_update_after_event,
       count(*)
FROM latest
GROUP BY 1, 2
ORDER BY 1;

-- 8. Formats of place that Phase 3 must handle
SELECT count(*) FILTER (WHERE place ~ '^[0-9]+ km [NSEW]{1,3} of ')        AS distance_format,
       count(*) FILTER (WHERE place ~ ' Earthquake$')                         AS named_event,
       count(*) FILTER (WHERE place !~ ',')                                   AS no_comma,
       count(*) FILTER (WHERE place ~ '[^\x01-\x7F]')                         AS non_ascii
FROM latest;
