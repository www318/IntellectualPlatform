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
