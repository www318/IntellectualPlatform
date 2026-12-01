"""P0 contract tests for the Harness kernel.

Pins the shapes that the kernel and its plugins exchange before any runtime
integration happens. The schemas under ``contracts/json-schema`` must accept
exactly what the dataclasses emit.
"""
from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from services.harness_kernel.contracts import (
    EVENT_TYPES,
    Answer,
    Capability,
    Citation,
    ContractError,
    Evidence,
    PluginManifest,
    RunEvent,
    RunRequest,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "contracts" / "json-schema"


def _schema(name: str) -> dict:
    schema = json.loads((SCHEMAS / name).read_text())
    Draft202012Validator.check_schema(schema)
    return schema


def _request(**overrides) -> RunRequest:
    values = {
        "tenant_id": "tenant-1",
        "user_id": "user-1",
        "question": "部署流程是什么？",
        "harness": "ipx.native",
        "plugin_config": {
            "ipx.rag.knowledge": {"knowledge_base_id": "kb-1", "top_k": 5},
            "ipx.agent.native": {"max_steps": 6},
        },
        "permission_mode": "auto",
    }
    values.update(overrides)
    return RunRequest(**values)


def _manifest_payload(**overrides) -> dict:
    payload = {
        "key": "ipx.rag.knowledge",
        "name": "Knowledge RAG",
        "version": "1.0.0",
        "trust": "builtin",
        "capabilities": [
            {"type": "retriever", "id": "knowledge"},
            {"type": "tool", "id": "knowledge_search"},
            {"type": "answer", "id": "grounded"},
        ],
        "config_schema": {"type": "object"},
        "permissions": ["knowledge:read", "tool:execute"],
    }
    payload.update(overrides)
    return payload


def test_run_request_has_no_business_identity_fields():
    names = {item.name for item in fields(RunRequest)}
    assert "agent_id" not in names
    assert "knowledge_base_id" not in names
    assert "kb_id" not in names
    # Knowledge binding is plugin configuration, not a kernel field.
    assert _request().plugin_config["ipx.rag.knowledge"]["knowledge_base_id"] == "kb-1"


def test_run_request_rejects_invalid_values():
    with pytest.raises(ContractError):
        _request(question="   ")
    with pytest.raises(ContractError):
        _request(permission_mode="root")
    with pytest.raises(ContractError):
        _request(plugin_config={"Bad Key": {}})
    with pytest.raises(ContractError):
        _request(plugin_config={"ipx.rag.knowledge": "not-a-mapping"})


def test_run_request_matches_schema():
    schema = _schema("harness-run-request.v1.json")
    Draft202012Validator(schema).validate(_request().to_dict())
    # The kernel contract forbids smuggling business identity back in.
    payload = _request().to_dict()
    payload["agent_id"] = "agent-1"
    with pytest.raises(Exception):
        Draft202012Validator(schema).validate(payload)


def test_run_event_roundtrip_and_validation():
    event = RunEvent(
        event_type="evidence", run_id="run-1", sequence_no=3,
        payload={"evidence_id": "e1", "score": 0.9},
    )
    assert RunEvent.from_dict(event.to_dict()).to_dict() == event.to_dict()
    with pytest.raises(ContractError):
        RunEvent(event_type="unknown", run_id="run-1", sequence_no=1)
    with pytest.raises(ContractError):
        RunEvent(event_type="done", run_id="run-1", sequence_no=-1)


def test_run_event_schema_matches_event_types():
    schema = _schema("harness-run-event.v1.json")
    assert set(schema["properties"]["event_type"]["enum"]) == set(EVENT_TYPES)
    Draft202012Validator(schema).validate(
        RunEvent(event_type="answer", run_id="run-1", sequence_no=0,
                 payload={"text": "ok"}).to_dict(),
    )


def test_evidence_citation_answer_serialization():
    evidence = Evidence(
        evidence_id="e1", source="handbook", title="部署手册",
        url="https://example.test/doc", score=0.87, excerpt="先构建再发布",
    )
    citation = Citation(evidence_id="e1", title="部署手册", url=evidence.url)
    answer = Answer(text="先构建再发布", citations=(citation,), usage={"completion_tokens": 12})
    assert evidence.to_dict()["score"] == 0.87
    assert answer.to_dict()["citations"][0]["evidence_id"] == "e1"
    with pytest.raises(ContractError):
        Evidence(evidence_id="e1", source="handbook", title="bad", score=float("nan"))


def test_plugin_manifest_from_dict_and_schema():
    manifest = PluginManifest.from_dict(_manifest_payload())
    assert [item.id for item in manifest.capabilities] == [
        "knowledge", "knowledge_search", "grounded",
    ]
    schema = _schema("harness-plugin-manifest.v1.json")
    Draft202012Validator(schema).validate(manifest.to_dict())


@pytest.mark.parametrize("overrides", [
    {"key": "Bad Key"},
    {"version": "1.0"},
    {"trust": "tenant-code"},
    {"capabilities": [{"type": "retriever"}]},
    {"capabilities": "not-a-list"},
    {"permissions": ["read-everything"]},
])
def test_plugin_manifest_rejects_invalid_payloads(overrides):
    with pytest.raises(ContractError):
        PluginManifest.from_dict(_manifest_payload(**overrides))


def test_plugin_manifest_rejects_duplicate_capabilities():
    duplicate = Capability("tool", "knowledge_search")
    with pytest.raises(ContractError):
        PluginManifest(
            key="ipx.rag.knowledge", name="RAG", version="1.0.0", trust="builtin",
            capabilities=(duplicate, duplicate),
        )
