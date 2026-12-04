"""PLG-04 配置引擎纯逻辑（schema 校验、secret 引用、脱敏）。"""
from __future__ import annotations

from services.plugin_platform.config import (
    missing_secrets,
    redact,
    resolve_values,
    validate_values,
)

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "base_url": {"type": "string", "format": "uri"},
        "timeout": {"type": "integer", "minimum": 1, "maximum": 300},
        "enabled": {"type": "boolean"},
        "credentials": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"token": {"type": "object"}},
        },
    },
    "required": ["base_url"],
}


def test_valid_values_pass():
    values, errors = validate_values(SCHEMA, {
        "base_url": "https://api.example.test",
        "timeout": 30,
        "enabled": True,
        "credentials": {"token": {"$secret": "ACME_TOKEN"}},
    })
    assert errors == []
    assert values["timeout"] == 30


def test_schema_violations_aggregated():
    _, errors = validate_values(SCHEMA, {
        "timeout": 9999,
        "unknown": 1,
    })
    joined = "\n".join(errors)
    assert "base_url" in joined          # required
    assert "9999" in joined or "maximum" in joined
    assert "unknown" in joined           # additionalProperties=false


def test_secret_ref_shape_validated():
    _, errors = validate_values(SCHEMA, {
        "base_url": "https://api.example.test",
        "credentials": {"token": {"$secret": "lower-case-bad"}},
    })
    assert any("$secret" in e for e in errors)

    _, errors = validate_values(SCHEMA, {
        "base_url": "https://api.example.test",
        "credentials": {"token": {"$secret": "OK_NAME", "extra": 1}},
    })
    assert any("only contain" in e for e in errors)


def test_resolve_values_expands_refs():
    resolved = resolve_values(
        {"credentials": {"token": {"$secret": "ACME_TOKEN"}}},
        resolver=lambda name, default="": "resolved-value" if name == "ACME_TOKEN" else default,
    )
    assert resolved == {"credentials": {"token": "resolved-value"}}


def test_resolve_values_missing_secret_becomes_empty():
    resolved = resolve_values(
        {"token": {"$secret": "NOT_SET_ANYWHERE"}},
        resolver=lambda name, default="": default,
    )
    assert resolved == {"token": ""}


def test_missing_secrets_reports_unique_names():
    missing = missing_secrets(
        {
            "a": {"$secret": "FIRST_MISSING"},
            "b": [{"$secret": "FIRST_MISSING"}, {"$secret": "SECOND_MISSING"}],
        },
        resolver=lambda name, default="": default,
    )
    assert missing == ["FIRST_MISSING", "SECOND_MISSING"]


def test_redact_never_returns_plaintext():
    masked = redact({
        "base_url": "https://api.example.test",
        "credentials": {"token": {"$secret": "ACME_TOKEN"}},
    })
    assert masked["credentials"]["token"]["$secret"] == "ACME_TOKEN"
    assert "$set" in masked["credentials"]["token"]
    assert "token" not in str(masked["credentials"].get("value", ""))


def test_empty_schema_is_open_object():
    _, errors = validate_values({}, {"anything": [1, 2]})
    assert errors == []


def test_non_object_values_rejected():
    _, errors = validate_values(SCHEMA, ["not", "a", "mapping"])
    assert errors == ["config values must be a JSON object"]
