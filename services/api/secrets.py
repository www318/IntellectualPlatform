"""Secret resolution and startup validation.

Secrets are read from files first (``IPX_SECRET_KEY_FILE``), then from the
environment. File-based injection is what Docker secrets, Kubernetes secrets
and systemd ``LoadCredential`` all use, so the same image works in every
environment without baking values into the container spec.

``IPX_ENV=prod`` (or ``IPX_STRICT_SECRETS=true``) turns weak or missing secrets
into a startup failure instead of a warning — a production API must not boot
with the compose defaults.
"""
from __future__ import annotations

import logging
import os

logger = logging.getLogger("ipx.secrets")

#: Values that ship in the repository and must never reach production.
DEV_DEFAULTS = {
    "local-compose-change-this-secret",
    "replace-this-local-secret-with-32-bytes-minimum",
    "local-compose-hmac-change-this",
    "change-this-local-password",
    "local-development-only-change-me",
}

#: Minimum length for a symmetric signing/encryption key.
MIN_SECRET_LENGTH = 32

REQUIRED_IN_PRODUCTION = ("IPX_SECRET_KEY", "IPX_JWT_SECRET", "IPX_INTERNAL_HMAC_SECRET")


def secret(name: str, default: str = "") -> str:
    """Read ``<NAME>_FILE`` when present, otherwise ``<NAME>``."""
    path = os.getenv(f"{name}_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                value = handle.read().strip()
            if value:
                return value
        except OSError as error:
            logger.error("could not read secret file for %s: %s", name, error)
    return os.getenv(name, default)


def strict() -> bool:
    return os.getenv("IPX_STRICT_SECRETS", "").strip().lower() in {"1", "true", "yes", "on"} or (
        os.getenv("IPX_ENV", "").strip().lower() in {"prod", "production"}
    )


def problems() -> list[str]:
    """Everything wrong with the current secret configuration."""
    found: list[str] = []
    for name in REQUIRED_IN_PRODUCTION:
        value = secret(name)
        if not value:
            found.append(f"{name} is not set")
        elif value in DEV_DEFAULTS:
            found.append(f"{name} still uses the development default")
        elif len(value) < MIN_SECRET_LENGTH:
            found.append(f"{name} is shorter than {MIN_SECRET_LENGTH} characters")
    return found


def validate_startup() -> list[str]:
    """Fail closed in production, warn in development. Returns the problems."""
    found = problems()
    if not found:
        return []
    if strict():
        raise RuntimeError("Refusing to start with insecure secrets: " + "; ".join(found))
    logger.warning("insecure development secrets in use: %s", "; ".join(found))
    return found
