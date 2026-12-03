"""Diagnostics: profile inspection, manifest validation, generated docs and CLI."""
from __future__ import annotations

import json

import pytest

from cli.ipx import main
from services.harness_kernel.contracts import (
    Capability,
    LifecycleScope,
    PluginManifest,
    PluginTrust,
    Requirement,
)
from services.harness_kernel.diagnostics import (
    inspect_harness,
    parse_profile,
    render_docs,
    validate_manifest,
)
from services.harness_kernel.profile import PluginSelection, ProfileLayer
from services.harness_kernel.registry import PluginRegistry
from services.harness_kernel.testing import (
    FakeAgentPort,
    FakeAgentRuntimePort,
    FakeAnswerPort,
    FakeContextPort,
    FakeEventSink,
    FakeModelPort,
    FakePolicyPort,
    FakeRetrieverPort,
    FakeToolPort,
)
from services.harness_plugins import builtin_registry, rag_knowledge
from services.harness_kernel.ports import (
    AgentPort,
    AgentRuntimePort,
    AnswerPort,
    ContextPort,
    EventSink,
    ModelPort,
    PolicyPort,
    RetrieverPort,
    ToolPort,
)


def _manifest(
    key: str,
    *,
    capabilities=(),
    requires=(),
    optional_requires=(),
    scope: LifecycleScope = LifecycleScope.APPLICATION,
    version: str = "1.0.0",
) -> PluginManifest:
    return PluginManifest(
        key=key,
        name=key,
        version=version,
        trust=PluginTrust.BUILTIN,
        capabilities=tuple(Capability(item[0], item[1]) for item in capabilities),
        requires=tuple(requires),
        optional_requires=tuple(optional_requires),
        lifecycle_scope=scope,
    )


def _registry(*manifests: PluginManifest) -> PluginRegistry:
    registry = PluginRegistry()
    for manifest in manifests:
        registry.register(manifest)
    return registry


def test_inspect_explains_selection_reason_and_config_origin():
    registry = _registry(
        _manifest(
            "ipx.agent.native",
            capabilities=(("agent", "plan"),),
            requires=(Requirement("tool", "filesystem"),),
        ),
        _manifest("ipx.tool.workspace", capabilities=(("tool", "filesystem"),)),
        _manifest(
            "ipx.context.facts",
            capabilities=(("context", "facts"),),
        ),
    )
    report = inspect_harness(
        [
            ProfileLayer("ipx.default", (
                PluginSelection("ipx.agent.native", config={"max_steps": 4}),
            )),
            ProfileLayer("workspace", (
                PluginSelection("ipx.agent.native", config={"max_steps": 8}),
                PluginSelection("ipx.context.facts"),
            )),
        ],
        registry,
    )
    by_key = {plugin["key"]: plugin for plugin in report["plugins"]}
    assert report["layers"] == ["ipx.default", "workspace"]
    assert [plugin["key"] for plugin in report["plugins"]] == [
        "ipx.tool.workspace", "ipx.agent.native", "ipx.context.facts",
    ]
    assert by_key["ipx.tool.workspace"]["reason"] == "dependency"
    assert by_key["ipx.tool.workspace"]["required_by"] == ["ipx.agent.native"]
    assert by_key["ipx.agent.native"]["reason"] == "selected"
    assert by_key["ipx.agent.native"]["selected_by"] == ["ipx.default", "workspace"]
    assert by_key["ipx.agent.native"]["config"] == {"max_steps": 8}
    assert by_key["ipx.agent.native"]["config_origins"] == {"max_steps": "workspace"}
    assert by_key["ipx.agent.native"]["requires"][0]["provider"] == "ipx.tool.workspace"
    assert by_key["ipx.context.facts"]["selected_by"] == ["workspace"]


def test_inspect_reports_missing_optional_dependency():
    registry = _registry(_manifest(
        "ipx.agent.native",
        capabilities=(("agent", "plan"),),
        optional_requires=(Requirement("context", "facts"),),
    ))
    report = inspect_harness(
        [ProfileLayer("ipx.default", (PluginSelection("ipx.agent.native"),))],
        registry,
    )
    optional = report["plugins"][0]["optional_requires"][0]
    assert optional["status"] == "missing"
    assert optional["provider"] is None


def test_parse_profile_accepts_wrapped_list_and_single_layer():
    layer = {"key": "ipx.default", "plugins": [{"key": "ipx.agent.native"}]}
    assert [item.key for item in parse_profile({"layers": [layer]})] == ["ipx.default"]
    assert [item.key for item in parse_profile([layer])] == ["ipx.default"]
    assert [item.key for item in parse_profile(layer)] == ["ipx.default"]


def test_validate_accepts_builtin_manifest():
    report = validate_manifest(rag_knowledge.MANIFEST.to_dict(), builtin_registry())
    assert report["valid"] is True
    assert report["problems"] == []
    assert report["key"] == "ipx.rag.knowledge"


def test_validate_rejects_code_fields_and_unknown_fields():
    report = validate_manifest({
        "key": "ipx.tenant.rule", "name": "Rule", "version": "1.0.0",
        "trust": "declarative", "capabilities": [],
        "entrypoint": "pkg.mod:main", "extra": True,
    })
    codes = {problem["code"] for problem in report["problems"]}
    assert report["valid"] is False
    assert {"entrypoint_not_allowed", "unknown_field"} <= codes


def test_validate_reports_kernel_conflict_and_capability_conflict():
    registry = builtin_registry()
    incompatible = dict(rag_knowledge.MANIFEST.to_dict(), compatibility=">=2.0.0 <3.0.0")
    report = validate_manifest(incompatible, registry)
    assert "incompatible_kernel" in {problem["code"] for problem in report["problems"]}

    conflicting = {
        "key": "ipx.other", "name": "Other", "version": "1.0.0", "trust": "builtin",
        "capabilities": [{"type": "tool", "id": "knowledge_search"}],
    }
    report = validate_manifest(conflicting, registry)
    assert "capability_conflict" in {problem["code"] for problem in report["problems"]}


def test_validate_reports_unresolved_and_optional_requirements():
    registry = builtin_registry()
    hard = validate_manifest({
        "key": "ipx.agent.broken", "name": "Broken", "version": "1.0.0", "trust": "builtin",
        "capabilities": [{"type": "agent", "id": "broken"}],
        "requires": ["retriever:nowhere"],
    }, registry)
    assert "unresolved_requirement" in {problem["code"] for problem in hard["problems"]}

    soft = validate_manifest({
        "key": "ipx.agent.optional", "name": "Optional", "version": "1.0.0", "trust": "builtin",
        "capabilities": [{"type": "agent", "id": "optional"}],
        "optional_requires": ["context:facts"],
    }, registry)
    assert soft["valid"] is True
    assert soft["warnings"][0]["code"] == "optional_requirement_missing"


def test_render_docs_contains_contracts_ports_and_plugins():
    text = render_docs(builtin_registry())
    assert "## 扩展点" in text
    assert "`tool.before_execute`" in text
    assert "## Manifest 字段" in text
    assert "## Ports" in text
    assert "RetrieverPort" in text
    assert "`ipx.rag.knowledge`" in text
    assert '"key": "ipx.example.hello"' in text


def test_fakes_satisfy_runtime_checkable_ports():
    assert isinstance(FakeModelPort(), ModelPort)
    assert isinstance(FakeToolPort(), ToolPort)
    assert isinstance(FakeAgentPort(), AgentPort)
    assert isinstance(FakeAgentRuntimePort(), AgentRuntimePort)
    assert isinstance(FakeRetrieverPort(), RetrieverPort)
    assert isinstance(FakeAnswerPort(), AnswerPort)
    assert isinstance(FakeContextPort(), ContextPort)
    assert isinstance(FakePolicyPort(), PolicyPort)
    assert isinstance(FakeEventSink(), EventSink)


def test_cli_inspect_and_validate(tmp_path, capsys):
    profile = tmp_path / "profile.json"
    profile.write_text(json.dumps({"layers": [{
        "key": "ipx.default",
        "plugins": [{"key": "ipx.agent.native", "config": {"max_steps": 6}}],
    }]}), encoding="utf-8")
    assert main(["harness", "inspect", str(profile)]) == 0
    output = capsys.readouterr().out
    assert "ipx.agent.native" in output
    assert "max_steps=6 (ipx.default)" in output

    assert main(["harness", "inspect", str(profile), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["plugins"][0]["key"] == "ipx.agent.native"

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "key": "ipx.example", "name": "Example", "version": "1.0.0",
        "trust": "builtin", "capabilities": [{"type": "tool", "id": "example"}],
    }), encoding="utf-8")
    assert main(["plugin", "validate", str(manifest)]) == 0
    assert "VALID ipx.example" in capsys.readouterr().out

    manifest.write_text(json.dumps({
        "key": "ipx.example", "name": "Example", "version": "1.0.0",
        "trust": "builtin", "capabilities": [], "entrypoint": "pkg.mod",
    }), encoding="utf-8")
    assert main(["plugin", "validate", str(manifest)]) == 1
    assert "entrypoint_not_allowed" in capsys.readouterr().out


def test_cli_docs_and_inspect_errors(tmp_path, capsys):
    assert main(["harness", "docs"]) == 0
    assert "tool.before_execute" in capsys.readouterr().out

    missing = tmp_path / "missing.json"
    missing.write_text(json.dumps({"layers": [{
        "key": "ipx.default", "plugins": [{"key": "ipx.absent"}],
    }]}), encoding="utf-8")
    assert main(["harness", "inspect", str(missing)]) == 1
    assert "unknown plugin" in capsys.readouterr().err
