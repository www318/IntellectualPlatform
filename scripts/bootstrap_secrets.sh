#!/usr/bin/env bash
# Create the secret files consumed by compose.prod.yaml (`*_FILE` variables).
# Values are generated locally and never printed; rotate by deleting a file and
# re-running. Refuses to overwrite an existing secret unless FORCE=yes.
set -euo pipefail

SECRET_DIR="${SECRET_DIR:-secrets}"
mkdir -p "$SECRET_DIR"
chmod 700 "$SECRET_DIR"

generate() {
  local name="$1" bytes="${2:-48}"
  local path="$SECRET_DIR/$name"
  if [[ -s "$path" && "${FORCE:-}" != "yes" ]]; then
    echo "[secrets] $name exists, keeping it"
    return
  fi
  openssl rand -base64 "$bytes" | tr -d '\n' > "$path"
  chmod 600 "$path"
  echo "[secrets] generated $name (${bytes} bytes)"
}

generate ipx_jwt_secret 48
generate ipx_secret_key 48
generate ipx_internal_hmac_secret 48
generate ipx_internal_token 48

echo "[secrets] done. Mount $SECRET_DIR through compose.prod.yaml secrets, never commit it."
