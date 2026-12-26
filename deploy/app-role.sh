#!/bin/bash
# Runs on the server at each release. The app signs in to Postgres as genie_app, which owns the app's own tables
# and nothing else. It is not a superuser, so the row rules hold for it, and a hole in the app stays in the app.
set -euo pipefail
password=$(sed -n 's/^APP_DB_PASSWORD=//p' .env)
docker compose exec -T db psql -q -v ON_ERROR_STOP=1 -U genie -d genie <<SQL
SELECT 'CREATE ROLE genie_app' WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'genie_app') \gexec
ALTER ROLE genie_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD '${password:?}';
ALTER DATABASE genie OWNER TO genie_app;
SELECT format('ALTER TABLE public.%I OWNER TO genie_app', tablename) FROM pg_tables WHERE schemaname = 'public' \gexec
SQL
