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
# The application role gets its own password. It falls back to POSTGRES_PASSWORD
# only so existing development setups keep working; in production the two must
# differ, because whoever holds the application password would otherwise also
# hold the superuser password, and a superuser bypasses row level security.
APP_PASSWORD="${IPX_DB_APP_PASSWORD:-${POSTGRES_PASSWORD:-change-this-local-password}}"
BOOTSTRAP_USER="${POSTGRES_USER:-postgres}"
BOOTSTRAP_DB="${POSTGRES_DB:-ipx}"

# This script only runs when the data volume is initialised for the first time.
# For a volume that already exists, run once as the superuser:
#   ALTER ROLE ipx_app PASSWORD '<IPX_DB_APP_PASSWORD>';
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

    -- The role may already exist from an earlier volume while the configured
    -- password changed since: without this every service fails to start with
    -- "password authentication failed for user ipx_app". Keeping the password
    -- in sync is what makes the script safe to run again.
    SELECT format(
        'ALTER ROLE %I WITH LOGIN NOSUPERUSER PASSWORD %L',
        :'app_user', :'app_password')
    \gexec
EOSQL

echo "application role ${APP_USER} is ready (NOSUPERUSER, RLS enforced)"
