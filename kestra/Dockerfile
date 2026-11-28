# Kestra image for this project (Phase 4).
# The official full image is about 5 GB because it bundles every plugin. We start from the
# slim image (about 250 MB, core only) and add just the two plugins our flow uses:
#   plugin-docker         -> io.kestra.plugin.docker.Run: runs our eq_pipeline image for each step
#   plugin-jdbc-postgres  -> io.kestra.plugin.jdbc.postgresql.Query: row-count report at the end
FROM kestra/kestra:v2.0.13-slim

RUN /app/kestra plugins install \
      io.kestra.plugin:plugin-docker:1.8.6 \
      io.kestra.plugin:plugin-jdbc-postgres:3.1.3
