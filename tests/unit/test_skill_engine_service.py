from __future__ import annotations

from dataclasses import replace

import pytest

from packages.skill_sdk import SkillPackage, SkillRegistry
from services.skill_engine import (
    Experience,
    SandboxRejected,
    SecurityReviewFailed,
    SkillEngine,
)


def experience(run_id: str, *, success: bool = True, signature: str = "contract.review") -> Experience:
    return Experience(run_id=run_id, tenant_id="tenant-1", signature=signature,
                      success=success, tool_sequence=("knowledge_search", "clause_check"))


def test_only_repeated_successes_become_candidates():
    engine = SkillEngine(SkillRegistry(), min_support=2)
    assert engine.learn([experience("r1")]) == []

    candidates = engine.learn([experience("r1"), experience("r2"), experience("r3", success=False)])
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.supporting_runs == ("r1", "r2")
    assert candidate.manifest.version == "0.1.0"
    assert candidate.manifest.permissions == ()
    assert candidate.manifest.tools == ("clause_check", "knowledge_search")
    assert candidate.manifest.name.startswith("auto-contract-review-")


def test_candidates_are_deduplicated_against_the_registry():
    registry = SkillRegistry()
    engine = SkillEngine(registry, min_support=1)
    first = engine.learn([experience("r1")])[0]

    package = SkillPackage(first.manifest, {"SKILL.md": "# ok"})
    engine.promote(first, package, security_ok=True)
    assert engine.learn([experience("r2")]) == []


def test_sandbox_and_security_gate_block_promotion():
    engine = SkillEngine(SkillRegistry(), min_support=1)
    candidate = engine.learn([experience("r1")])[0]

    with pytest.raises(SecurityReviewFailed):
        engine.promote(candidate, SkillPackage(candidate.manifest, {"SKILL.md": "# ok"}),
                       security_ok=False)

    broken = SkillPackage(replace(candidate.manifest, entrypoint="run.py"), {"SKILL.md": "# ok"})
    with pytest.raises(SandboxRejected, match="entrypoint"):
        engine.promote(candidate, broken, security_ok=True)


def test_promotion_stops_at_review_and_publish_needs_a_human():
    registry = SkillRegistry(permission_baseline=set())
    engine = SkillEngine(registry, min_support=1)
    candidate = engine.learn([experience("r1")])[0]
    package = SkillPackage(candidate.manifest, {"SKILL.md": "# ok"})

    record = engine.promote(candidate, package, security_ok=True)
    assert record.status == "REVIEWING"

    with pytest.raises(KeyError, match="evidence"):
        engine.publish("unknown-skill", reviewer="alice")

    published = engine.publish(record.manifest.name, reviewer="alice")
    assert published.status == "PUBLISHED"
    assert published.history[-1]["evidence"]["supporting_runs"] == ["r1"]
