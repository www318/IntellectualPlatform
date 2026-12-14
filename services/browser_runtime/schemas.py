"""Browser Runtime 的统一数据契约 — compatibility re-export.

Implementation lives in :mod:`packages.browser_contract.schemas` so that
``packages.connector_hub.connectors.web`` can use the same dataclasses without
importing ``services``. Classes are identical objects (no wrappers).
"""
from __future__ import annotations

from packages.browser_contract.schemas import (
    SUPPORTED_FORMATS,
    BrowserFetchRequest,
    BrowserFetchResult,
    MoliResult,
)

__all__ = [
    "SUPPORTED_FORMATS",
    "BrowserFetchRequest",
    "BrowserFetchResult",
    "MoliResult",
]
