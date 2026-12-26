#!/usr/bin/env bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="${APP_DB_PASSWORD:-jobagent_app_pw}" \
  -v db_name="$POSTGRES_DB" \
  -v owner_role="$POSTGRES_USER" \
  -f /docker/postgres/app_grants.sql
