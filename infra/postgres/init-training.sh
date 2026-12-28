#!/bin/sh
set -eu

psql -X -v ON_ERROR_STOP=1 -h "$PGHOST" -U "$PGUSER" -d clients_db <<'SQL'
SELECT pg_advisory_lock(7419026);
\getenv training_password TRAINING_DB_PASSWORD
SELECT format('CREATE ROLE training LOGIN PASSWORD %L', :'training_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'training') \gexec
SELECT 'CREATE DATABASE training_db OWNER training'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'training_db') \gexec
REVOKE CONNECT ON DATABASE training_db FROM PUBLIC;
REVOKE CONNECT ON DATABASE clients_db FROM PUBLIC;
SQL
