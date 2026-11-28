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


def _identity_contract():
    import yaml

    path = ROOT / "contracts/openapi/identity-v1.yaml"
    return path, yaml.safe_load(path.read_text())


def test_identity_contract_matches_the_java_controllers():
    path, document = _identity_contract()
    assert validator.compare_java_to_openapi(path, document) == []
    operations = validator.parse_controllers()
    documented = sum(
        1
        for item in document["paths"].values()
        for method in item
        if method in {"get", "post", "put", "delete", "patch"}
    )
    assert documented == len(operations) >= 20


def test_contract_comparison_detects_route_and_field_drift():
    """A rubber-stamp comparator is worse than none: prove it fails on drift."""
    path, document = _identity_contract()

    document["paths"].pop("/api/v1/mcp-endpoints")
    document["paths"]["/api/v1/ghost"] = {"get": {"responses": {"200": {"description": "x"}}}}
    document["components"]["schemas"]["LoginRequest"]["required"] = ["tenantSlug"]
    document["paths"]["/api/v1/auth/login"]["post"]["responses"] = {"201": {"description": "x"}}
    document["paths"]["/api/v1/auth/me"]["get"]["parameters"] = [
        {"name": "ghostId", "in": "path", "required": True, "schema": {"type": "string"}}
    ]

    problems = "\n".join(validator.compare_java_to_openapi(path, document))
    assert "missing from the contract" in problems
    assert "no controller implements it" in problems
    assert "required fields differ" in problems
    assert "returns 200 but the contract documents" in problems
    assert "path parameters differ" in problems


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
