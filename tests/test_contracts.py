from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("validate_contracts", ROOT / "scripts/validate_contracts.py")
validator = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(validator)


def test_contract_bundle_validates():
    assert validator.main() == 0


def test_document_event_schemas_share_envelope():
    import json

    schemas = list((ROOT / "contracts/events").glob("*.schema.json"))
    assert len(schemas) >= 3
    for path in schemas:
        schema = json.loads(path.read_text())
        assert {"id", "type", "occurred_at", "tenant_id", "trace_id", "data"} <= set(schema["required"])


def test_flyway_migrations_are_sequential_and_synced():
    import re

    source = ROOT / "deployments/postgres/migrations"
    target = ROOT / "services/identity-java/src/main/resources/db/migration"
    files = sorted(source.glob("V*.sql"))
    versions = [int(re.match(r"V(\d+)_", path.name).group(1)) for path in files]
    assert versions == list(range(1, len(versions) + 1))
    assert {p.name for p in files} == {p.name for p in target.glob("V*.sql")}
    for path in files:
        assert (target / path.name).read_bytes() == path.read_bytes()
