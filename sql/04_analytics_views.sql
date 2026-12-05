-- Phase 3: analytical views, one per project question. They JOIN the fact table to its
-- dimensions and aggregate. The transform script (re)creates them on every run.
-- Regional comparisons use magnitude 4.5+ only: small quakes are over-reported where US
-- regional networks are dense (Alaska, Puerto Rico...), so counting them would favour those places.

-- Question 1 (Where): which regions record the most M4.5+ earthquakes, and which produce the strongest?
CREATE OR REPLACE VIEW analytics.vw_region_strength AS
SELECT r.region_name,
       r.region_type,
       count(*)                                    AS quakes_m45_plus,
       count(*) FILTER (WHERE f.magnitude >= 6.0)  AS quakes_m6_plus,
       max(f.magnitude)                            AS max_magnitude,
       round(avg(f.magnitude)::numeric, 2)         AS avg_magnitude,
       round(avg(f.depth_km)::numeric, 1)          AS avg_depth_km
FROM analytics.fact_earthquake f
JOIN analytics.dim_region r ON r.region_key = f.region_key
WHERE f.magnitude >= 4.5
GROUP BY r.region_name, r.region_type;

-- Question 2 (How deep): share of shallow / intermediate / deep quakes per region and magnitude band.
-- share_pct = this depth class / all quakes of the same region and band.
CREATE OR REPLACE VIEW analytics.vw_depth_profile AS
SELECT r.region_name,
       f.mag_band,
       f.depth_class,
       count(*) AS quake_count,
       round(100.0 * count(*) / sum(count(*)) OVER (PARTITION BY r.region_name, f.mag_band), 1) AS share_pct
FROM analytics.fact_earthquake f
JOIN analytics.dim_region r ON r.region_key = f.region_key
GROUP BY r.region_name, f.mag_band, f.depth_class;

-- Question 3 (When): M4.5+ quakes per region and month, and the change vs the same month a year earlier.
-- Every region with any M4.5+ quake gets every month (0 when nothing happened), so the
-- year-over-year comparison never skips a month.
CREATE OR REPLACE VIEW analytics.vw_monthly_activity AS
WITH months AS (
    SELECT DISTINCT year, month, month_name FROM analytics.dim_date
),
regions AS (
    SELECT DISTINCT f.region_key
    FROM analytics.fact_earthquake f
    WHERE f.magnitude >= 4.5
),
counts AS (
    SELECT f.region_key, d.year, d.month, count(*) AS quakes
    FROM analytics.fact_earthquake f
    JOIN analytics.dim_date d ON d.date_key = f.date_key
    WHERE f.magnitude >= 4.5
    GROUP BY f.region_key, d.year, d.month
),
grid AS (
    SELECT g.region_key, m.year, m.month, m.month_name, coalesce(c.quakes, 0) AS quakes_m45_plus
    FROM regions g
    CROSS JOIN months m
    LEFT JOIN counts c ON c.region_key = g.region_key AND c.year = m.year AND c.month = m.month
)
SELECT r.region_name,
       g.year,
       g.month,
       g.month_name,
       g.quakes_m45_plus,
       prev.quakes_m45_plus                         AS same_month_last_year,
       g.quakes_m45_plus - prev.quakes_m45_plus     AS change_vs_last_year,
       CASE WHEN prev.quakes_m45_plus > 0
            THEN round(100.0 * (g.quakes_m45_plus - prev.quakes_m45_plus) / prev.quakes_m45_plus, 1)
       END                                          AS change_pct
FROM grid g
JOIN analytics.dim_region r ON r.region_key = g.region_key
LEFT JOIN grid prev ON prev.region_key = g.region_key AND prev.year = g.year - 1 AND prev.month = g.month;

-- Dashboard (Phase 5): one row per clean earthquake with the dimension names, so the dashboard
-- reads one view instead of repeating the JOINs. The dashboard filters and aggregates it with
-- the same rules as the three views above (regional comparisons at magnitude 4.5+).
CREATE OR REPLACE VIEW analytics.vw_dashboard_events AS
SELECT f.event_id,
       f.event_time,
       d.full_date,
       d.year,
       d.month,
       f.latitude,
       f.longitude,
       f.depth_km,
       f.magnitude,
       f.depth_class,
       f.mag_band,
       f.status,
       f.place,
       r.region_name,
       r.region_type,
       n.network_code
FROM analytics.fact_earthquake f
JOIN analytics.dim_date d    ON d.date_key = f.date_key
JOIN analytics.dim_region r  ON r.region_key = f.region_key
JOIN analytics.dim_network n ON n.network_key = f.network_key;
