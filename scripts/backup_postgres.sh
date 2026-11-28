#!/usr/bin/env bash
# Logical PostgreSQL backup with checksum and retention.
#
# Local mode (default) uses pg_dump from PATH against whatever PGHOST/PGUSER
# point at. Container mode (IPX_PG_CONTAINER=ipx-postgres-1) shells into the
# running database container, which is what the compose stack needs.
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DB_NAME="${POSTGRES_DB:-ipx}"
DB_USER="${POSTGRES_USER:-ipx}"
CONTAINER="${IPX_PG_CONTAINER:-}"

mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TARGET="$BACKUP_DIR/ipx-$STAMP.dump"

echo "[backup] dumping $DB_NAME -> $TARGET"
if [[ -n "$CONTAINER" ]]; then
  docker exec "$CONTAINER" pg_dump -U "$DB_USER" -Fc --no-owner "$DB_NAME" > "$TARGET"
else
  pg_dump -U "$DB_USER" -Fc --no-owner "$DB_NAME" > "$TARGET"
fi

if [[ ! -s "$TARGET" ]]; then
  echo "[backup] ERROR: dump is empty" >&2
  rm -f "$TARGET"
  exit 1
fi

CHECKSUM_FILE="$TARGET.sha256"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$BACKUP_DIR" && sha256sum "$(basename "$TARGET")" > "$(basename "$CHECKSUM_FILE")")
else
  (cd "$BACKUP_DIR" && shasum -a 256 "$(basename "$TARGET")" > "$(basename "$CHECKSUM_FILE")")
fi

# Verify the archive is readable before anyone relies on it.
if [[ -n "$CONTAINER" ]]; then
  docker exec -i "$CONTAINER" pg_restore --list > /dev/null < "$TARGET"
else
  pg_restore --list "$TARGET" > /dev/null
fi

SIZE="$(wc -c < "$TARGET" | tr -d ' ')"
echo "[backup] OK $(basename "$TARGET") ${SIZE} bytes $(cat "$CHECKSUM_FILE")"

if [[ "$RETENTION_DAYS" -gt 0 ]]; then
  find "$BACKUP_DIR" -name 'ipx-*.dump*' -type f -mtime "+$RETENTION_DAYS" -print -delete
fi
