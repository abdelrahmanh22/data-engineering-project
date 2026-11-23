-- TEST ONLY: removes the rows added by inject_bad_row.sql (and nothing else).
-- Run: docker exec -i eq_postgres psql -U de_user -d earthquakes < sql/tests/remove_test_rows.sql

DELETE FROM raw_data.earthquakes
WHERE source_url = 'manual-test'
  AND run_id = '00000000-0000-0000-0000-000000000bad';

SELECT count(*) AS test_rows_left FROM raw_data.earthquakes WHERE source_url = 'manual-test';
