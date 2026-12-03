"""Minimal semver ranges used by manifest compatibility and dependencies.

The kernel only needs a deterministic answer to "does this version fall in this
range", so the grammar is deliberately small: conjunction-only clauses separated
by commas or spaces. Supported operators are ``>= > <= < == = ^ ~`` plus bare
``x.y.z`` and wildcards (``1.x`` / ``2.*``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_CLAUSE = re.compile(
    r"^(?P<op>>=|<=|==|=|>|<|\^|~)?"
    r"(?P<major>\d+)"
    r"(?:\.(?P<minor>\d+|x|\*))?"
    r"(?:\.(?P<patch>\d+|x|\*))?$"
)
_CLAUSE_SEPARATOR = re.compile(r"[,\s]+")


class VersionError(ValueError):
    """A version or range string is not in the supported grammar."""


@dataclass(frozen=True, slots=True, order=True)
class Version:
    major: int
    minor: int = 0
    patch: int = 0

    @classmethod
    def parse(cls, value: str) -> "Version":
        if not isinstance(value, str):
            raise VersionError(f"version must be a string: {value!r}")
        match = _CLAUSE.fullmatch(value.strip())
        if match is None or match.group("op"):
            raise VersionError(f"invalid version: {value!r}")
        return cls._from_match(match, value)

    @classmethod
    def _from_match(cls, match: re.Match[str], source: str) -> "Version":
        parts: list[int] = []
        for name in ("major", "minor", "patch"):
            raw = match.group(name)
            if raw is None or raw in {"x", "*"}:
                parts.append(0)
            else:
                parts.append(int(raw))
        if any(raw in {"x", "*"} for raw in (match.group("minor"), match.group("patch"))):
            raise VersionError(f"wildcards are only valid in ranges: {source!r}")
        return cls(*parts)

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


def parse_version(value: str) -> Version:
    return Version.parse(value)


def satisfies(version: str, spec: str) -> bool:
    """True when ``version`` satisfies every clause of ``spec``."""
    candidate = Version.parse(version)
    return all(_clause_matches(candidate, clause) for clause in _clauses(spec))


def validate_range(spec: str) -> None:
    """Raise :class:`VersionError` for an invalid range; return otherwise."""
    for clause in _clauses(spec):
        _parse_clause(clause)


def _clauses(spec: str) -> tuple[str, ...]:
    if not isinstance(spec, str):
        raise VersionError(f"range must be a string: {spec!r}")
    clauses = tuple(item for item in _CLAUSE_SEPARATOR.split(spec.strip()) if item)
    if not clauses:
        raise VersionError("range must not be empty")
    return clauses


@dataclass(frozen=True, slots=True)
class _Clause:
    lower: Version | None
    lower_inclusive: bool
    upper: Version | None
    upper_inclusive: bool


def _clause_matches(candidate: Version, clause: str) -> bool:
    bound = _parse_clause(clause)
    if bound.lower is not None:
        if candidate < bound.lower or (candidate == bound.lower and not bound.lower_inclusive):
            return False
    if bound.upper is not None:
        if candidate > bound.upper or (candidate == bound.upper and not bound.upper_inclusive):
            return False
    return True


def _parse_clause(clause: str) -> _Clause:
    match = _CLAUSE.fullmatch(clause)
    if match is None:
        raise VersionError(f"invalid range clause: {clause!r}")
    op = match.group("op") or "="
    minor, patch = match.group("minor"), match.group("patch")
    wildcard_minor = minor in {"x", "*"}
    wildcard_patch = patch in {"x", "*"}

    if op in {"^", "~"}:
        base = Version._from_match(match, clause)
        if op == "^":
            ceiling = (
                Version(base.major + 1, 0, 0)
                if base.major > 0
                else Version(0, base.minor + 1, 0)
            )
        else:
            ceiling = Version(base.major, base.minor + 1, 0)
        return _Clause(base, True, ceiling, False)

    if wildcard_minor:
        if op not in {"=", "=="}:
            raise VersionError(f"wildcards only support equality: {clause!r}")
        major = int(match.group("major"))
        return _Clause(Version(major, 0, 0), True, Version(major + 1, 0, 0), False)

    if wildcard_patch:
        if op not in {"=", "=="}:
            raise VersionError(f"wildcards only support equality: {clause!r}")
        base = Version(int(match.group("major")), int(match.group("minor")), 0)
        return _Clause(base, True, Version(base.major, base.minor + 1, 0), False)

    exact = Version._from_match(match, clause)
    if op in {"=", "=="}:
        return _Clause(exact, True, exact, True)
    if op == ">=":
        return _Clause(exact, True, None, False)
    if op == ">":
        return _Clause(exact, False, None, False)
    if op == "<=":
        return _Clause(None, False, exact, True)
    return _Clause(None, False, exact, False)
