"""Minimal semver ranges — compatibility re-export.

The implementation moved to :mod:`packages.harness_contracts.versioning` so
that shared contracts can live in ``packages`` without importing ``services``.
"""
from __future__ import annotations

from packages.harness_contracts.versioning import (
    _CLAUSE,
    _CLAUSE_SEPARATOR,
    Version,
    VersionError,
    _Clause,
    _clause_matches,
    _clauses,
    _parse_clause,
    parse_version,
    satisfies,
    validate_range,
)

__all__ = [
    "Version",
    "VersionError",
    "parse_version",
    "satisfies",
    "validate_range",
]
