from __future__ import annotations

import importlib.util
import re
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


def test_application_database_role_is_not_a_superuser():
    """RLS is the tenant isolation guarantee, and a superuser bypasses it.

    The official postgres image creates POSTGRES_USER as a superuser, so the
    application must connect through a separate non-superuser role.
    """
    compose = (ROOT / "deployments/compose/compose.yaml").read_text()
    identity_block = re.search(r"^  identity:\n(?:(?: {4}.*)?\n)*", compose, re.M)
    assert identity_block, "the identity service block must exist in compose"
    block = identity_block.group(0)
    assert "DATABASE_USER:" in block
    assert "POSTGRES_USER" not in block, "the app must not connect as the bootstrap superuser"

    init_script = ROOT / "deployments/postgres/init/01-create-app-role.sh"
    assert init_script.exists(), "the non-superuser application role must be created on first boot"
    body = init_script.read_text()
    assert "NOSUPERUSER" in body
    assert "ipx_app" in body


def test_java_services_scope_the_tenant_setting_inside_a_transaction():
    """`set_config(..., true)` is transaction local: outside a transaction RLS
    filters every row away, because the policy cannot read the tenant id."""
    service = ROOT / "services/identity-java/src/main/java/com/ipx/identity/tool/ToolRegistryService.java"
    body = service.read_text()
    for method in ("public List<ToolView> list(", "public ToolView load(", "public List<EndpointView> listEndpoints("):
        index = body.index(method)
        preceding = body[max(0, index - 200):index]
        assert "@Transactional" in preceding, f"{method} must run inside a transaction"


def test_flyway_migrations_are_ordered_and_synced():
    import re

    source = ROOT / "deployments/postgres/migrations"
    target = ROOT / "services/identity-java/src/main/resources/db/migration"
    files = sorted(source.glob("V*.sql"))
    versions = [int(re.match(r"V(\d+)_", path.name).group(1)) for path in files]
    # Flyway requires unique, strictly increasing versions. Gaps are legal and
    # are used on purpose: V013/V014 carry the WP11.4 tool platform and the
    # WP11.6 endpoint health columns, keeping the numbering of the upstream
    # plan so the two can be reconciled later.
    assert len(set(versions)) == len(versions)
    assert versions == sorted(versions)
    assert versions[0] == 1
    assert {p.name for p in files} == {p.name for p in target.glob("V*.sql")}
    for path in files:
        assert (target / path.name).read_bytes() == path.read_bytes()
