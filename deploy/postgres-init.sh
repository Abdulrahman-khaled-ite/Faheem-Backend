#!/bin/sh
set -eu
psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
    --set=web_password="$FAHEEM_WEB_DB_PASSWORD" --set=worker_password="$FAHEEM_WORKER_DB_PASSWORD" <<'SQL'
CREATE ROLE faheem_web LOGIN PASSWORD :'web_password';
CREATE ROLE faheem_worker LOGIN PASSWORD :'worker_password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO faheem_web, faheem_worker;
SQL
