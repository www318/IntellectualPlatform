from __future__ import annotations

import pytest

from packages.skill_sdk import (
    SkillPackage,
    SkillPermissionError,
    SkillRegistry,
    SkillStateError,
    SkillValidationError,
    parse_front_matter,
    scan_secrets,
)

SKILL_MD = """---
name: contract-review
version: 1.2.0
description: 合同条款审查
scope: department
entrypoint: scripts/review.py
tools: [knowledge_search, clause_checker]
permissions:
  - document:read
  - clause:analyze
---
# 合同审查

检查付款条款与违约责任。
"""

FILES = {"SKILL.md": SKILL_MD, "scripts/review.py": "print('ok')"}


def package(**overrides) -> SkillPackage:
    files = dict(FILES)
    files.update(overrides)
    return SkillPackage.from_files(files)


def test_front_matter_parses_scalars_inline_and_block_lists():
    header, body = parse_front_matter(SKILL_MD)
    assert header["name"] == "contract-review"
    assert header["tools"] == ["knowledge_search", "clause_checker"]
    assert header["permissions"] == ["document:read", "clause:analyze"]
    assert "检查付款条款" in body


def test_package_requires_skill_md_entrypoint_and_safe_paths():
    with pytest.raises(SkillValidationError, match="SKILL.md"):
        SkillPackage.from_files({"readme.md": "x"})
    with pytest.raises(SkillValidationError, match="entrypoint"):
        SkillPackage.from_files({"SKILL.md": SKILL_MD})
    with pytest.raises(SkillValidationError, match="escapes"):
        SkillPackage.from_files({**FILES, "../evil.py": ""})


def test_manifest_rules_reject_bad_names_versions_and_permissions():
    bad = SKILL_MD.replace("name: contract-review", "name: Contract_Review")
    with pytest.raises(SkillValidationError, match="kebab"):
        SkillPackage.from_files({**FILES, "SKILL.md": bad})
    bad = SKILL_MD.replace("version: 1.2.0", "version: v1")
    with pytest.raises(SkillValidationError, match="semver"):
        SkillPackage.from_files({**FILES, "SKILL.md": bad})
    bad = SKILL_MD.replace("- clause:analyze", "- clause.analyze")
    with pytest.raises(SkillValidationError, match="permission"):
        SkillPackage.from_files({**FILES, "SKILL.md": bad})


def test_packages_cannot_ship_credentials():
    assert scan_secrets("api_key: 'sk-abcdefghijklmnop'") == ["generic_credential", "openai_key"]
    leaky = package(**{"scripts/review.py": "API_KEY = 'sk-live-1234567890abcdef'"})
    registry = SkillRegistry()
    with pytest.raises(SkillPermissionError, match="credentials"):
        registry.register(leaky)


def test_publish_requires_review_evidence_and_cannot_escalate_permissions():
    registry = SkillRegistry(permission_baseline={"document:read"})
    registry.register(package())
    registry.transition("contract-review", "TESTING")
    registry.transition("contract-review", "REVIEWING")

    with pytest.raises(SkillPermissionError, match="evidence"):
        registry.publish("contract-review", reviewer="alice", evidence={})
    with pytest.raises(SkillPermissionError, match="reviewer"):
        registry.publish("contract-review", reviewer="  ",
                         evidence={"tests_passed": True, "security_review": True})
    with pytest.raises(SkillPermissionError, match="baseline"):
        registry.publish("contract-review", reviewer="alice",
                         evidence={"tests_passed": True, "security_review": True})

    allowed = SkillRegistry(permission_baseline={"document:read", "clause:analyze"})
    allowed.register(package())
    allowed.transition("contract-review", "TESTING")
    allowed.transition("contract-review", "REVIEWING")
    record = allowed.publish("contract-review", reviewer="alice",
                             evidence={"tests_passed": True, "security_review": True})
    assert record.status == "PUBLISHED" and record.reviewer == "alice"


def test_lifecycle_transitions_are_guarded():
    registry = SkillRegistry(permission_baseline={"document:read", "clause:analyze"})
    registry.register(package())
    with pytest.raises(SkillStateError, match="cannot move"):
        registry.transition("contract-review", "REVIEWING")

    registry.transition("contract-review", "TESTING")
    registry.transition("contract-review", "REVIEWING")
    with pytest.raises(SkillStateError, match="publish"):
        registry.transition("contract-review", "PUBLISHED")
    registry.publish("contract-review", reviewer="alice",
                     evidence={"tests_passed": True, "security_review": True})
    registry.transition("contract-review", "DEPRECATED")
    assert registry.get("contract-review").status == "DEPRECATED"
    assert len(registry.get("contract-review").history) == 5
