#!/bin/sh
# Runs once, when the data directory is empty. The superuser is for this step only.
set -eu
psql -v ON_ERROR_STOP=1 -v owner_pw="$TENERIFE_OWNER_PASSWORD" -v app_pw="$TENERIFE_APP_PASSWORD" \
  -U "$POSTGRES_USER" -d postgres <<'SQL'
CREATE ROLE tenerife_owner LOGIN PASSWORD :'owner_pw';
CREATE ROLE tenerife_app LOGIN PASSWORD :'app_pw';
CREATE DATABASE tenerife OWNER tenerife_owner;
REVOKE ALL ON DATABASE tenerife FROM PUBLIC;
GRANT CONNECT ON DATABASE tenerife TO tenerife_app;
SQL
