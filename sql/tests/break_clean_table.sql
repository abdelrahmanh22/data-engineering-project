-- TEST ONLY: simulates a broken load by deleting 10 rows from the clean fact table, to prove
-- the post-load SQL checks catch it (raw vs clean reconciliation no longer matches).
--
-- Run:  docker exec -i eq_postgres psql -U de_user -d earthquakes < sql/tests/break_clean_table.sql
-- Then: docker compose run --rm transform --checks-only   (expected: reconciliation FAIL, exit code 1)
-- Fix:  docker compose run --rm transform                 (full reload restores every row)

DELETE FROM analytics.fact_earthquake
WHERE event_id IN (SELECT event_id FROM analytics.fact_earthquake ORDER BY event_id LIMIT 10);

SELECT count(*) AS fact_rows_now FROM analytics.fact_earthquake;
