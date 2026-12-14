"""Minimal semver ranges used by plugin compatibility (``services/harness_kernel/versioning.py``).

The kernel module is a compatibility re-export of
``packages.harness_contracts.versioning``; these tests pin the grammar and
range semantics the registry/diagnostics depend on, and assert the re-export
stays wired to the shared implementation.
"""
from __future__ import annotations

import importlib

import pytest

from services.harness_kernel import versioning as kernel_versioning
from services.harness_kernel.versioning import Version, VersionError, parse_version, satisfies, validate_range


def test_version_parse_format_ordering_and_invalid_inputs():
    assert parse_version("1") == Version(1, 0, 0)
    assert parse_version("1.2") == Version(1, 2, 0)
    assert parse_version("1.2.3") == Version(1, 2, 3)
    assert parse_version(" 1.2.3 ") == Version(1, 2, 3)
    assert parse_version("0.0.0") == Version(0, 0, 0)
    assert parse_version("10.20.30") == Version(10, 20, 30)
    # Leading zeros are parsed as integers.
    assert parse_version("01.02.03") == Version(1, 2, 3)
    assert parse_version("1.2.3") is not parse_version("1.2.3")

    version = Version(1, 2, 3)
    assert (version.major, version.minor, version.patch) == (1, 2, 3)
    assert str(version) == "1.2.3"
    assert str(parse_version("2")) == "2.0.0"
    assert str(parse_version("0.3")) == "0.3.0"

    # Frozen dataclass with order + hash: usable as dict/set keys and sortable.
    assert version == Version(1, 2, 3)
    assert hash(version) == hash(Version(1, 2, 3))
    assert len({Version(1, 2, 3), Version(1, 2, 3), Version(1, 2, 4)}) == 2
    with pytest.raises(AttributeError):
        version.patch = 4
    ordered = sorted([
        parse_version("2.0.0"), parse_version("1.10.0"), parse_version("1.2.3"),
        parse_version("1.2.10"), parse_version("1.2.3"), parse_version("0.9.9"),
    ])
    assert [str(v) for v in ordered] == ["0.9.9", "1.2.3", "1.2.3", "1.2.10", "1.10.0", "2.0.0"]
    assert parse_version("1.2.3") < parse_version("1.2.10") < parse_version("1.10.0") < parse_version("2.0.0")
    assert parse_version("1.2.3") <= parse_version("1.2.3") <= parse_version("1.2.4")

    assert issubclass(VersionError, ValueError)
    for bad in (
        "", "   ", "v1.2.3", "1.2.3-beta", "1.2.3+build", "1.2.3.4", "1..2", "1.2.",
        ".1.2", "a.b.c", "1.x", "1.2.x", "1.*", ">=1.2.3", "^1.2.3", "~1.2",
        "-1.2.3", "1. 2.3", "1,2,3",
    ):
        with pytest.raises(VersionError):
            parse_version(bad)
    for bad in (None, 123, 1.2, Version(1, 2, 3), ["1.2.3"]):
        with pytest.raises(VersionError):
            parse_version(bad)  # type: ignore[arg-type]


def test_satisfies_comparison_operators_and_conjunctions():
    # Bare, = and == are exact versions.
    assert satisfies("1.2.3", "1.2.3") is True
    assert satisfies("1.2.4", "1.2.3") is False
    assert satisfies("1.2.0", "1.2") is True
    assert satisfies("1.2.3", "1.2") is False
    assert satisfies("1.2.3", "=1.2.3") is True
    assert satisfies("1.2.3", "==1.2.3") is True
    assert satisfies("1.2.4", "=1.2.3") is False

    # >= / > / <= / < boundaries are inclusive or exclusive as written.
    assert [satisfies(v, ">=1.2.3") for v in ("1.2.2", "1.2.3", "1.2.4", "2.0.0")] == [False, True, True, True]
    assert [satisfies(v, ">1.2.3") for v in ("1.2.2", "1.2.3", "1.2.4", "2.0.0")] == [False, False, True, True]
    assert [satisfies(v, "<=1.2.3") for v in ("1.2.2", "1.2.3", "1.2.4")] == [True, True, False]
    assert [satisfies(v, "<1.2.3") for v in ("1.2.2", "1.2.3", "1.2.4")] == [True, False, False]

    # Conjunctions are separated by commas and/or whitespace.
    for spec in (">=1.2.0, <2.0.0", ">=1.2.0 <2.0.0", ">=1.2.0,<2.0.0", "  >=1.2.0 ,  <2.0.0  "):
        assert [satisfies(v, spec) for v in ("1.1.9", "1.2.0", "1.9.9", "2.0.0")] == [False, True, True, False], spec
    mixed = ">=1.2.0  <=1.5.0, >1.2.5"
    assert [satisfies(v, mixed) for v in ("1.2.0", "1.2.5", "1.2.6", "1.5.0", "1.5.1")] == [
        False, False, True, True, False,
    ]
    # A syntactically valid but unsatisfiable conjunction is simply false.
    assert satisfies("1.5.0", ">=2.0.0 <1.0.0") is False
    # Empty clauses from trailing/extra separators are ignored.
    assert satisfies("1.5.0", ">=1.0.0,") is True
    assert satisfies("1.5.0", ", >=1.0.0 ,") is True


def test_satisfies_caret_tilde_and_wildcards():
    # Caret: compatible within the left-most non-zero component.
    assert [satisfies(v, "^1.2.3") for v in ("1.2.2", "1.2.3", "1.2.4", "1.9.9", "2.0.0")] == [
        False, True, True, True, False,
    ]
    assert [satisfies(v, "^2.0.0") for v in ("2.0.0", "2.9.9", "3.0.0")] == [True, True, False]
    assert [satisfies(v, "^0.2.3") for v in ("0.2.2", "0.2.3", "0.2.9", "0.3.0")] == [False, True, True, False]
    # For 0.0.x the implementation bumps the minor component: [0.0.3, 0.1.0).
    assert [satisfies(v, "^0.0.3") for v in ("0.0.2", "0.0.3", "0.0.9", "0.1.0")] == [False, True, True, False]
    assert [satisfies(v, "^1") for v in ("0.9.9", "1.0.0", "1.9.9", "2.0.0")] == [False, True, True, False]

    # Tilde: allows patch-level changes under the specified minor; a missing
    # minor defaults to 0, so ~1 is [1.0.0, 1.1.0) rather than all of 1.x.
    assert [satisfies(v, "~1.2.3") for v in ("1.2.2", "1.2.3", "1.2.9", "1.3.0")] == [False, True, True, False]
    assert [satisfies(v, "~1.2") for v in ("1.1.9", "1.2.0", "1.2.9", "1.3.0")] == [False, True, True, False]
    assert [satisfies(v, "~1") for v in ("0.9.9", "1.0.0", "1.0.9", "1.1.0", "1.9.9", "2.0.0")] == [
        False, True, True, False, False, False,
    ]
    assert [satisfies(v, "~0.2.3") for v in ("0.2.3", "0.2.9", "0.3.0")] == [True, True, False]

    # Wildcards are ranges, only valid on the equality operator.
    assert [satisfies(v, "1.x") for v in ("0.9.9", "1.0.0", "1.9.9", "2.0.0")] == [False, True, True, False]
    assert [satisfies(v, "1.*") for v in ("0.9.9", "1.0.0", "1.9.9", "2.0.0")] == [False, True, True, False]
    assert [satisfies(v, "1.2.x") for v in ("1.1.9", "1.2.0", "1.2.99", "1.3.0")] == [False, True, True, False]
    assert [satisfies(v, "1.2.*") for v in ("1.1.9", "1.2.0", "1.2.99", "1.3.0")] == [False, True, True, False]
    for spec in ("=1.x", "==1.*", "=1.2.x", "==1.2.*"):
        assert satisfies("1.2.5", spec) is True, spec
        assert satisfies("2.0.0", spec) is False, spec
    assert [satisfies(v, "1.x, >=1.5.0") for v in ("1.4.9", "1.5.0", "1.9.9", "2.0.0")] == [False, True, True, False]

    for bad in (">=1.x", ">1.*", "<=1.2.x", "<1.2.*", "^1.x", "~1.2.x", "~1.*", "^1.*"):
        with pytest.raises(VersionError):
            satisfies("1.2.3", bad)


def test_validate_range_and_error_paths():
    for spec in (
        "1.2.3", "=1.2.3", "==1.2.3", ">=1.2.3", ">1.2.3", "<=1.2.3", "<1.2.3",
        ">=1.0.0, <2.0.0", "  >=1.0.0  <2.0.0 ", ">=1.0.0,", "^1.2.3", "~1.2",
        "1.x", "1.*", "1.2.x", "1.2.*", "=1.x", "^0.0.1",
    ):
        assert validate_range(spec) is None, spec
    # The validator checks grammar only; a contradictory range is still well-formed.
    assert validate_range(">=2.0.0 <1.0.0") is None
    assert satisfies("1.5.0", ">=2.0.0 <1.0.0") is False

    for bad in (
        "", "   ", ",", ",,", "not-a-range", "v1.2.3", "1.2.3.4",
        ">=1.x", ">1.*", "<=1.2.x", "^1.x", "~1.2.x", "*", "1.2.3 || 2.0.0",
        ">= 1.2.3", "!=1.2.3", "1.2.3 - 2.0.0", ">=1.0.0, <", "1.2.x.3",
    ):
        with pytest.raises(VersionError):
            validate_range(bad)
    for bad in (None, 123, ["1.2.3"]):
        with pytest.raises(VersionError):
            validate_range(bad)  # type: ignore[arg-type]

    # Invalid versions/specs raise instead of being treated as "not matching".
    for version, spec in (
        ("1.2.3.4", ">=1.0.0"),
        ("1.x", ">=1.0.0"),
        ("", "*"),
        (None, ">=1.0.0"),
    ):
        with pytest.raises(VersionError):
            satisfies(version, spec)  # type: ignore[arg-type]
    for spec in ("", "   ", ",", "not-a-range", ">=1.x", "*"):
        with pytest.raises(VersionError):
            satisfies("1.2.3", spec)


def test_kernel_versioning_is_a_re_export_of_contract_versioning():
    shared = importlib.import_module("packages.harness_contracts.versioning")
    assert kernel_versioning.Version is shared.Version
    assert kernel_versioning.VersionError is shared.VersionError
    assert kernel_versioning.parse_version is shared.parse_version
    assert kernel_versioning.satisfies is shared.satisfies
    assert kernel_versioning.validate_range is shared.validate_range
    assert kernel_versioning.__all__ == ["Version", "VersionError", "parse_version", "satisfies", "validate_range"]

    from services.harness_kernel import (
        VersionError as KernelVersionError,
        parse_version as kernel_parse_version,
        satisfies as kernel_satisfies,
        validate_range as kernel_validate_range,
    )

    assert KernelVersionError is shared.VersionError
    assert kernel_parse_version("1.2.3") == shared.Version(1, 2, 3)
    assert kernel_satisfies("1.5.0", "^1.2.0") is True
    assert kernel_satisfies("2.0.0", "^1.2.0") is False
    assert kernel_validate_range("^1.0.0") is None
    with pytest.raises(KernelVersionError):
        kernel_validate_range(">=1.x")
    with pytest.raises(KernelVersionError):
        kernel_parse_version("1.2.3.4")
