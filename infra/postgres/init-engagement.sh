#!/bin/sh
set -eu

psql -X -v ON_ERROR_STOP=1 -h "$PGHOST" -U "$PGUSER" -d clients_db <<'SQL'
SELECT pg_advisory_lock(7419026);
\getenv engagement_password ENGAGEMENT_DB_PASSWORD
SELECT format('CREATE ROLE engagement LOGIN PASSWORD %L', :'engagement_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'engagement') \gexec
SELECT 'CREATE DATABASE engagement_db OWNER engagement'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'engagement_db') \gexec
REVOKE CONNECT ON DATABASE engagement_db FROM PUBLIC;
REVOKE CONNECT ON DATABASE clients_db FROM PUBLIC;
SQL
