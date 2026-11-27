#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE="$ROOT/deployments/postgres/migrations"
TARGET="$ROOT/services/identity-java/src/main/resources/db/migration"
mkdir -p "$TARGET"
find "$TARGET" -type f -name 'V*.sql' -delete
cp "$SOURCE"/V*.sql "$TARGET"/
