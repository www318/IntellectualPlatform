#!/bin/bash
# Create the non-superuser application role.
#
# The official postgres image creates POSTGRES_USER as a superuser, and a
# superuser bypasses row level security entirely. Every table in this schema
# relies on RLS as its tenant isolation guarantee, so the application must
# connect as a role WITHOUT superuser rights.
#
# The superuser is kept for bootstrapping and for Flyway, which needs DDL.
set -euo pipefail

APP_USER="${IPX_DB_APP_USER:-ipx_app}"
APP_PASSWORD="${POSTGRES_PASSWORD:-change-this-local-password}"
BOOTSTRAP_USER="${POSTGRES_USER:-postgres}"
BOOTSTRAP_DB="${POSTGRES_DB:-ipx}"

# The heredoc is quoted on purpose: the SQL contains dollar quoting and must
# not be expanded by the shell. The values are passed as psql variables.
#
# The role is created through \gexec rather than a DO block, because psql does
# not substitute variables inside dollar-quoted strings.
psql -v ON_ERROR_STOP=1 \
     --username "$BOOTSTRAP_USER" \
     --dbname "$BOOTSTRAP_DB" \
     --set=app_user="$APP_USER" \
     --set=app_password="$APP_PASSWORD" <<-'EOSQL'
    SELECT format(
        'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L',
        :'app_user', :'app_password')
    WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'app_user')
    \gexec
    GRANT USAGE ON SCHEMA public TO :"app_user";
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO :"app_user";
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO :"app_user";
    ALTER DEFAULT PRIVILEGES IN SCHEMA public
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_user";
EOSQL

echo "application role ${APP_USER} is ready (NOSUPERUSER, RLS enforced)"
