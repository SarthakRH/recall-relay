#!/bin/sh
# Local development only: runs once, when the pgdata volume is first initialised.
# Creates the application role and database. Passwords come from the container
# environment; none are embedded here. CREATEDB lets pytest create its test database.
# Production roles and grants are defined separately in T16.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v app_user="$APP_DB_USER" -v app_password="$APP_DB_PASSWORD" -v app_db="$APP_DB_NAME" <<'SQL'
CREATE ROLE :"app_user" LOGIN CREATEDB PASSWORD :'app_password';
CREATE DATABASE :"app_db" OWNER :"app_user";
SQL
