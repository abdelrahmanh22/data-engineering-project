-- TEST ONLY: adds one impossible earthquake to the raw layer to prove the pre-load checks stop
-- the pipeline. Latitude 200 does not exist (max 90) and magnitude -1 is below our 2.5 minimum.
-- The row is tagged with a fixed test run_id and source_url so remove_test_rows.sql can delete
-- exactly this row afterwards.
--
-- Run:  docker exec -i eq_postgres psql -U de_user -d earthquakes < sql/tests/inject_bad_row.sql
-- Then: docker compose run --rm transform        (expected: PIPELINE STOPPED, exit code 1)
--   or: run the main_pipeline flow in Kestra     (expected: the clean task turns red)
-- Undo: docker exec -i eq_postgres psql -U de_user -d earthquakes < sql/tests/remove_test_rows.sql

INSERT INTO raw_data.earthquakes
    (time, latitude, longitude, depth, mag, magtype, net, id, updated, place, type, status,
     magerror, deptherror, horizontalerror, source_url, run_id)
VALUES
    ('2025-06-15T10:00:00.000Z', '200', '30.5', '10', '-1', 'ml', 'us', 'test_bad_row_1',
     '2025-06-15T10:30:00.000Z', '10 km N of Test City, Egypt', 'earthquake', 'reviewed',
     '0.1', '1.0', '5.0', 'manual-test', '00000000-0000-0000-0000-000000000bad')
ON CONFLICT (id) DO NOTHING;   -- safe to run twice: the test row is only added once

SELECT id, latitude, mag, run_id FROM raw_data.earthquakes WHERE source_url = 'manual-test';
