-- Phase 3: post-load data quality checks (SQL), run after the star schema is loaded.
-- One row per check: check_name, threshold, actual, passed.
-- The transform script runs this inside the load transaction: if any row has passed = false,
-- it logs the failures, rolls the load back (the previous good data stays) and exits with code 1.
-- You can also run this file by itself in pgAdmin to see the result table.

WITH
fact AS (SELECT * FROM analytics.fact_earthquake),

-- What the clean table should contain: the latest version of every raw event of type earthquake.
latest_raw AS (
    SELECT DISTINCT ON (id) id, type
    FROM raw_data.earthquakes
    ORDER BY id,
             CASE WHEN pg_input_is_valid(updated, 'timestamptz') THEN updated::timestamptz END DESC NULLS LAST,
             ingested_at DESC
),
expected AS (
    SELECT count(*) AS n FROM latest_raw WHERE lower(trim(type)) = 'earthquake'
),

checks AS (
    -- 1. the fact table is not empty
    SELECT 1 AS check_order, 'fact rows loaded' AS check_name, '> 0' AS threshold,
           count(*)::text AS actual, count(*) > 0 AS passed
    FROM fact

    -- 2. primary key is unique (the PRIMARY KEY constraint guarantees it; we prove it)
    UNION ALL
    SELECT 2, 'event_id unique', '0 duplicates',
           (count(*) - count(DISTINCT event_id))::text, count(*) = count(DISTINCT event_id)
    FROM fact

    -- 3-6. foreign key integrity: every fact row finds its dimension row
    UNION ALL
    SELECT 3, 'every fact row has a dim_date row', '0 orphans', count(*)::text, count(*) = 0
    FROM fact f LEFT JOIN analytics.dim_date d ON d.date_key = f.date_key WHERE d.date_key IS NULL
    UNION ALL
    SELECT 4, 'every fact row has a dim_region row', '0 orphans', count(*)::text, count(*) = 0
    FROM fact f LEFT JOIN analytics.dim_region r ON r.region_key = f.region_key WHERE r.region_key IS NULL
    UNION ALL
    SELECT 5, 'every fact row has a dim_mag_type row', '0 orphans', count(*)::text, count(*) = 0
    FROM fact f LEFT JOIN analytics.dim_mag_type m ON m.mag_type_key = f.mag_type_key WHERE m.mag_type_key IS NULL
    UNION ALL
    SELECT 6, 'every fact row has a dim_network row', '0 orphans', count(*)::text, count(*) = 0
    FROM fact f LEFT JOIN analytics.dim_network n ON n.network_key = f.network_key WHERE n.network_key IS NULL

    -- 7. no NULLs: required columns, error columns and their has_* flags
    UNION ALL
    SELECT 7, 'no NULL in any fact column (error columns and flags included)', '0 rows',
           count(*)::text, count(*) = 0
    FROM fact
    WHERE event_time IS NULL OR latitude IS NULL OR longitude IS NULL OR depth_km IS NULL
       OR magnitude IS NULL OR status IS NULL OR place IS NULL OR usgs_updated_at IS NULL
       OR mag_error IS NULL OR depth_error IS NULL OR horizontal_error IS NULL
       OR has_mag_error IS NULL OR has_depth_error IS NULL OR has_horizontal_error IS NULL

    -- 8. optional error columns: share not reported by USGS (has_* = false) under the threshold
    UNION ALL
    SELECT 8, 'missing rate of each error column (has_* = false)', '<= 10%',
           round(greatest(avg((NOT has_mag_error)::int), avg((NOT has_depth_error)::int),
                          avg((NOT has_horizontal_error)::int)) * 100, 2)::text || '%',
           greatest(avg((NOT has_mag_error)::int), avg((NOT has_depth_error)::int),
                    avg((NOT has_horizontal_error)::int)) <= 0.10
    FROM fact

    -- 9-12. valid numeric ranges
    UNION ALL
    SELECT 9, 'latitude between -90 and 90', '0 outside', count(*)::text, count(*) = 0
    FROM fact WHERE latitude NOT BETWEEN -90 AND 90
    UNION ALL
    SELECT 10, 'longitude between -180 and 180', '0 outside', count(*)::text, count(*) = 0
    FROM fact WHERE longitude NOT BETWEEN -180 AND 180
    UNION ALL
    SELECT 11, 'magnitude between 2.5 and 10', '0 outside', count(*)::text, count(*) = 0
    FROM fact WHERE magnitude NOT BETWEEN 2.5 AND 10
    UNION ALL
    SELECT 12, 'depth between -10 and 800 km', '0 outside', count(*)::text, count(*) = 0
    FROM fact WHERE depth_km NOT BETWEEN -10 AND 800

    -- 13. derived columns agree with the values they come from
    UNION ALL
    SELECT 13, 'depth_class and mag_band match depth and magnitude', '0 mismatches',
           count(*)::text, count(*) = 0
    FROM fact
    WHERE depth_class <> CASE WHEN depth_km < 70 THEN 'shallow' WHEN depth_km <= 300 THEN 'intermediate' ELSE 'deep' END
       OR mag_band <> CASE WHEN magnitude < 4.5 THEN 'M2.5-4.5' WHEN magnitude < 6.0 THEN 'M4.5-6.0' ELSE 'M6.0+' END

    -- 14. date_key is the UTC date of the event
    UNION ALL
    SELECT 14, 'date_key equals the UTC date of event_time', '0 mismatches',
           count(*)::text, count(*) = 0
    FROM fact
    WHERE date_key <> to_char(event_time AT TIME ZONE 'UTC', 'YYYYMMDD')::integer

    -- 15. raw vs clean reconciliation
    UNION ALL
    SELECT 15, 'clean rows = latest raw earthquakes (reconciliation)',
           (SELECT n FROM expected)::text || ' expected',
           (SELECT count(*) FROM fact)::text,
           (SELECT count(*) FROM fact) = (SELECT n FROM expected)
)
SELECT check_order, check_name, threshold, actual, passed
FROM checks
ORDER BY check_order;
