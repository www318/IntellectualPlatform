"""plugin_spec 清单校验与适配器。"""
from __future__ import annotations

import copy
import json

import pytest

from packages.plugin_spec import (
    PluginPackageManifest,
    PluginSpecError,
    validate_package_dir,
)
from packages.plugin_spec.adapters import to_kernel_manifest, to_l1_manifest
from services.harness_kernel.contracts import PluginTrust


def _valid_manifest() -> dict:
    return {
        "key": "acme.cost-guard",
        "name": "Cost Guard",
        "version": "1.0.0",
        "type": "tool",
        "description": "observes tool spend",
        "runtime": "process",
        "entrypoint": ["python", "-m", "main"],
        "capabilities": [{"type": "tool", "id": "acme.estimate"}],
        "requires": ["tool:acme.base"],
        "permissions": ["tool:read", "tool:execute"],
        "hooks": [
            {"event": "tool.pre_invoke", "effect": "deny", "tool": "*",
             "message": "budget exceeded"},
        ],
        "config_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"budget": {"type": "number"}},
        },
        "compatibility": ">=1.0.0 <2.0.0",
        "network": "egress_allowlist",
        "allowed_hosts": ["api.acme.example"],
        "sandbox": {"max_memory_mb": 256, "max_cpu_seconds": 30},
        "marketplace": {"publisher": "Acme", "categories": ["finops"]},
    }


def test_valid_manifest_roundtrip():
    manifest = PluginPackageManifest.from_dict(_valid_manifest())
    assert manifest.key == "acme.cost-guard"
    assert manifest.runtime == "process"
    assert manifest.entrypoint == ("python", "-m", "main")
    assert manifest.allowed_hosts == ("api.acme.example",)
    again = PluginPackageManifest.from_dict(manifest.to_dict())
    assert again == manifest
    assert again.digest() == manifest.digest()


def test_digest_is_key_order_independent():
    payload = _valid_manifest()
    shuffled = dict(reversed(list(payload.items())))
    assert (
        PluginPackageManifest.from_dict(payload).digest()
        == PluginPackageManifest.from_dict(shuffled).digest()
    )


def test_missing_required_fields_aggregated():
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict({})
    errors = "\n".join(excinfo.value.errors)
    assert "key" in errors
    assert "name" in errors
    assert "version" in errors
    assert "entrypoint" in errors


def test_invalid_version_and_permission_rejected():
    payload = _valid_manifest()
    payload["version"] = "1.0"
    payload["permissions"] = ["Tool Read"]
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    errors = "\n".join(excinfo.value.errors)
    assert "semver" in errors
    assert "<resource>:<action>" in errors


def test_shell_metacharacter_in_entrypoint_rejected():
    payload = _valid_manifest()
    payload["entrypoint"] = ["python", "-c", "import os; os.system('x')"]
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("shell metacharacters" in e for e in excinfo.value.errors)


def test_post_invoke_deny_hook_rejected():
    payload = _valid_manifest()
    payload["hooks"] = [{"event": "tool.post_invoke", "effect": "deny"}]
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("post_invoke" in e for e in excinfo.value.errors)


def test_deny_hook_without_tool_permission_rejected():
    payload = _valid_manifest()
    payload["permissions"] = ["knowledge:read"]
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("tool:execute" in e for e in excinfo.value.errors)


def test_egress_requires_hosts_and_none_forbids_hosts():
    payload = _valid_manifest()
    payload["allowed_hosts"] = []
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("allowed_hosts" in e for e in excinfo.value.errors)

    payload = _valid_manifest()
    payload["network"] = "none"
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("egress_allowlist" in e for e in excinfo.value.errors)


def test_config_schema_requires_explicit_additional_properties():
    payload = _valid_manifest()
    payload["config_schema"] = {"type": "object", "properties": {}}
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("additionalProperties" in e for e in excinfo.value.errors)


def test_sandbox_bounds():
    payload = _valid_manifest()
    payload["sandbox"] = {"max_memory_mb": 99999}
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("max_memory_mb" in e for e in excinfo.value.errors)


def test_duplicate_capability_rejected():
    payload = _valid_manifest()
    payload["capabilities"] = [
        {"type": "tool", "id": "acme.estimate"},
        {"type": "tool", "id": "acme.estimate"},
    ]
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("duplicate capability" in e for e in excinfo.value.errors)


def test_unknown_top_level_property_rejected_by_schema():
    payload = _valid_manifest()
    payload["totally_unknown"] = 1
    with pytest.raises(PluginSpecError) as excinfo:
        PluginPackageManifest.from_dict(payload)
    assert any("Additional properties" in e or "totally_unknown" in e
               for e in excinfo.value.errors)


def test_validate_package_dir(tmp_path):
    (tmp_path / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "ipx-plugin.json").write_text(
        json.dumps(_valid_manifest()), encoding="utf-8",
    )
    manifest = validate_package_dir(tmp_path)
    assert manifest.key == "acme.cost-guard"

    broken = copy.deepcopy(_valid_manifest())
    broken["entrypoint"] = ["missing.py"]
    (tmp_path / "ipx-plugin.json").write_text(json.dumps(broken), encoding="utf-8")
    with pytest.raises(PluginSpecError) as excinfo:
        validate_package_dir(tmp_path)
    assert any("does not exist" in e for e in excinfo.value.errors)


def test_validate_package_dir_missing_manifest(tmp_path):
    with pytest.raises(PluginSpecError) as excinfo:
        validate_package_dir(tmp_path)
    assert any("missing manifest" in e for e in excinfo.value.errors)


def test_to_kernel_manifest_is_subprocess_trust():
    manifest = PluginPackageManifest.from_dict(_valid_manifest())
    kernel = to_kernel_manifest(manifest)
    assert kernel.trust is PluginTrust.SUBPROCESS
    assert kernel.key == manifest.key
    assert [cap.id for cap in kernel.capabilities] == ["acme.estimate"]
    assert kernel.compatibility == ">=1.0.0 <2.0.0"


def test_to_l1_manifest_keeps_permission_binding():
    manifest = PluginPackageManifest.from_dict(_valid_manifest())
    l1 = to_l1_manifest(manifest)
    assert l1.key == "acme.cost-guard"
    assert set(l1.permissions) == {"tool:read", "tool:execute"}
    assert len(l1.hooks) == 1
    assert l1.hooks[0].effect == "deny"
