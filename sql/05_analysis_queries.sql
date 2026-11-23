-- Phase 3: SQL exploration with JOINs. Run any query on its own in the pgAdmin Query Tool.
-- Why JOINs: the fact table stores only keys (date_key, region_key, ...); the names live in
-- the dimension tables. A JOIN on the key brings the name back next to each earthquake.

-- 1. Raw vs clean row counts (traceability)
SELECT 'raw rows (all versions, all runs)'        AS layer, count(*) AS rows FROM raw_data.earthquakes
UNION ALL
SELECT 'raw distinct events',                       count(DISTINCT id) FROM raw_data.earthquakes
UNION ALL
SELECT 'clean earthquakes (fact_earthquake)',       count(*) FROM analytics.fact_earthquake
UNION ALL
SELECT 'regions (dim_region)',                      count(*) FROM analytics.dim_region
UNION ALL
SELECT 'days (dim_date)',                           count(*) FROM analytics.dim_date;

-- 2. What each cleaning rule did in the latest run
SELECT step, rule, rows_before, rows_after, rows_affected, note
FROM analytics.cleaning_log
WHERE run_id = (SELECT run_id FROM analytics.cleaning_log ORDER BY logged_at DESC LIMIT 1)
ORDER BY step;

-- 3. The 10 strongest earthquakes with their region, date and magnitude scale (3 JOINs)
SELECT f.magnitude, m.mag_type_code, d.full_date, r.region_name, f.place, f.depth_km
FROM analytics.fact_earthquake f
JOIN analytics.dim_region   r ON r.region_key   = f.region_key
JOIN analytics.dim_date     d ON d.date_key     = f.date_key
JOIN analytics.dim_mag_type m ON m.mag_type_key = f.mag_type_key
ORDER BY f.magnitude DESC, f.event_time
LIMIT 10;

-- 4. Earthquakes per year: all, M4.5+, M5+, M6+, average depth (JOIN with dim_date)
SELECT d.year,
       count(*)                                   AS quakes,
       count(*) FILTER (WHERE f.magnitude >= 4.5) AS m45_plus,
       count(*) FILTER (WHERE f.magnitude >= 5.0) AS m5_plus,
       count(*) FILTER (WHERE f.magnitude >= 6.0) AS m6_plus,
       round(avg(f.depth_km)::numeric, 1)         AS avg_depth_km
FROM analytics.fact_earthquake f
JOIN analytics.dim_date d ON d.date_key = f.date_key
GROUP BY d.year
ORDER BY d.year;

-- 5. The busiest months worldwide for M4.5+ (spikes such as aftershock sequences)
SELECT d.year, d.month_name, count(*) AS m45_plus
FROM analytics.fact_earthquake f
JOIN analytics.dim_date d ON d.date_key = f.date_key
WHERE f.magnitude >= 4.5
GROUP BY d.year, d.month, d.month_name
ORDER BY m45_plus DESC
LIMIT 5;

-- 6. Which networks report the small earthquakes? (why regional comparisons use M4.5+)
SELECT n.network_code,
       count(*)                                    AS all_quakes,
       count(*) FILTER (WHERE f.magnitude >= 4.5)  AS m45_plus,
       round(100.0 * count(*) FILTER (WHERE f.magnitude < 4.5) / count(*), 1) AS pct_below_4_5
FROM analytics.fact_earthquake f
JOIN analytics.dim_network n ON n.network_key = f.network_key
GROUP BY n.network_code
ORDER BY all_quakes DESC;

-- 7. The three views, one per question
SELECT * FROM analytics.vw_region_strength ORDER BY quakes_m45_plus DESC LIMIT 10;               -- Q1 Where
SELECT * FROM analytics.vw_depth_profile WHERE region_name = 'Japan' ORDER BY mag_band, depth_class;  -- Q2 How deep
SELECT * FROM analytics.vw_monthly_activity WHERE region_name = 'Russia' ORDER BY year, month;      -- Q3 When
