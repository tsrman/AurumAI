# Keep the existing pgvector PostgreSQL16 data format and add controlled
# partition maintenance. pg_partman background worker is deliberately not loaded.
# The Debian release is pinned: the floating pg16 tag moved to Debian 13, where the pinned
# pg_partman build does not exist, and a new C library would change the collation of data
# volumes created on this image.
FROM pgvector/pgvector:pg16-bookworm
COPY install-partman.sh /usr/local/bin/install-partman.sh
RUN sh /usr/local/bin/install-partman.sh
COPY partman.sql /docker-entrypoint-initdb.d/03-partman.sql
