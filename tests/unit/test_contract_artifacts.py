"""契约与内核实现必须说的是同一件事。

Schema 只检查了自己合法还不够：``DocumentIR.to_dict()``、``WorkflowIR.to_dict()``
和 ``Fact.to_dict()`` 一旦偏离契约，下游的 Go/Java/Rust 服务就会解析失败。
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from packages.context_model import Fact
from packages.document_ir import Block, DocumentIR, Page
from packages.event_core import EventEnvelope
from packages.workflow_ir import compile_workflow

ROOT = Path(__file__).resolve().parents[2]
SCHEMAS = ROOT / "contracts/json-schema"


@pytest.fixture(scope="module")
def validator_class():
    jsonschema = pytest.importorskip("jsonschema")
    return jsonschema.Draft202012Validator


def load(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text())


def test_every_schema_is_a_valid_draft_2020_12_schema(validator_class):
    paths = sorted(SCHEMAS.glob("*.json"))
    assert paths, "contracts/json-schema must not be empty"
    for path in paths:
        validator_class.check_schema(json.loads(path.read_text()))


def test_event_envelope_matches_contract(validator_class):
    envelope = EventEnvelope(
        event_type="document.version.created",
        tenant_id="tenant-1",
        source="enterprise-core",
        aggregate_id="doc-1",
        aggregate_version=2,
        payload={"document_id": "doc-1"},
    )
    errors = list(validator_class(load("event-envelope.v1.json")).iter_errors(envelope.to_dict()))
    assert errors == []


def test_document_ir_matches_contract(validator_class):
    document = DocumentIR(
        document_id="doc-1",
        tenant_id="tenant-1",
        source_uri="rustfs://contracts/a.pdf",
        pages=(Page(1, 595, 842),),
        blocks=(Block("b1", "paragraph", "正文", page=1),),
        acl_subjects=frozenset({"user-1"}),
    )
    errors = list(validator_class(load("document-ir.v1.json")).iter_errors(document.to_dict()))
    assert errors == []


def test_workflow_ir_matches_contract(validator_class):
    compiled = compile_workflow({
        "workflow_id": "supplier-review",
        "version": 1,
        "nodes": [
            {"id": "fetch", "type": "query", "config": {"query": "select 1"}},
            {
                "id": "approve",
                "type": "human_approval",
                "depends_on": ["fetch"],
                "config": {"operation": "erp.update", "approvers": ["cfo"], "ttl_seconds": 600, "params": {}},
            },
        ],
    })
    errors = list(validator_class(load("workflow-ir.v1.json")).iter_errors(compiled.ir.to_dict()))
    assert errors == []


def test_fact_matches_contract(validator_class):
    fact = Fact(
        tenant_id="tenant-1",
        subject="张三",
        predicate="RESPONSIBLE_FOR",
        object="采购",
        valid_from=datetime(2025, 1, 1, tzinfo=UTC),
        recorded_from=datetime(2025, 1, 1, tzinfo=UTC),
        evidence_ids=("ev-1",),
    )
    errors = list(validator_class(load("fact.v1.json")).iter_errors(fact.to_dict()))
    assert errors == []


def test_asyncapi_declares_every_domain_topic():
    yaml = pytest.importorskip("yaml")
    from packages.event_core import DEAD_LETTER_TOPIC, TOPIC_BY_DOMAIN

    document = yaml.safe_load((ROOT / "contracts/asyncapi/ipx-events.v1.yaml").read_text())
    addresses = {channel["address"] for channel in document["channels"].values()}
    assert set(TOPIC_BY_DOMAIN.values()) <= addresses
    assert DEAD_LETTER_TOPIC in addresses
