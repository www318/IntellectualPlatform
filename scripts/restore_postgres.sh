#!/usr/bin/env bash
# Restore a dump produced by scripts/backup_postgres.sh.
#
#   scripts/restore_postgres.sh backups/ipx-20260101T000000Z.dump [target_db]
#
# Destructive: the target database is dropped and recreated. Requires an
# explicit CONFIRM=yes so it cannot run by accident from a loop or CI.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: $0 <dump-file> [target-db]" >&2
  exit 2
fi

DUMP="$1"
TARGET_DB="${2:-${POSTGRES_DB:-ipx}}"
DB_USER="${POSTGRES_USER:-ipx}"
CONTAINER="${IPX_PG_CONTAINER:-}"

if [[ ! -f "$DUMP" ]]; then
  echo "[restore] ERROR: $DUMP not found" >&2
  exit 1
fi
if [[ "${CONFIRM:-}" != "yes" ]]; then
  echo "[restore] refusing to overwrite '$TARGET_DB' without CONFIRM=yes" >&2
  exit 3
fi

if [[ -f "$DUMP.sha256" ]]; then
  echo "[restore] verifying checksum"
  (cd "$(dirname "$DUMP")" && shasum -a 256 -c "$(basename "$DUMP").sha256" 2>/dev/null || sha256sum -c "$(basename "$DUMP").sha256")
fi

echo "[restore] recreating $TARGET_DB from $(basename "$DUMP")"
if [[ -n "$CONTAINER" ]]; then
  docker exec "$CONTAINER" psql -U "$DB_USER" -d postgres -c "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE)"
  docker exec "$CONTAINER" psql -U "$DB_USER" -d postgres -c "CREATE DATABASE \"$TARGET_DB\""
  docker exec -i "$CONTAINER" pg_restore -U "$DB_USER" -d "$TARGET_DB" --no-owner --exit-on-error < "$DUMP"
else
  psql -U "$DB_USER" -d postgres -c "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE)"
  psql -U "$DB_USER" -d postgres -c "CREATE DATABASE \"$TARGET_DB\""
  pg_restore -U "$DB_USER" -d "$TARGET_DB" --no-owner --exit-on-error < "$DUMP"
fi

echo "[restore] OK; run the migration job next so Flyway state is consistent"
