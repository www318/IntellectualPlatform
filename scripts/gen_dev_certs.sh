#!/usr/bin/env bash
# Self-signed certificate for local TLS testing.
# Production must use a real certificate (Let's Encrypt, ACME, or your CA).
set -euo pipefail

CERT_DIR="${CERT_DIR:-deployments/nginx/certs}"
DAYS="${DAYS:-825}"

mkdir -p "$CERT_DIR"
if [[ -f "$CERT_DIR/privkey.pem" && "${FORCE:-}" != "yes" ]]; then
  echo "[certs] $CERT_DIR already has a key; set FORCE=yes to regenerate" >&2
  exit 0
fi

openssl req -x509 -nodes -newkey rsa:2048 -days "$DAYS" \
  -keyout "$CERT_DIR/privkey.pem" \
  -out "$CERT_DIR/fullchain.pem" \
  -subj "/C=CN/ST=Local/L=Local/O=IPX Dev/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,DNS:ipx.local,IP:127.0.0.1"

chmod 600 "$CERT_DIR/privkey.pem"
echo "[certs] wrote $CERT_DIR/{fullchain,privkey}.pem (valid $DAYS days)"
