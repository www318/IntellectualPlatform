"""IPX Skills 经验学习闭环（文档 §10.2）。

执行 → Trace → 评估 → 经验抽取 → Skill 生成 → 候选 → 沙箱测试 → 安全评估
→ 人工评审 → 注册 → 发布。

这份实现只负责「候选」这一步的严谨性：

* 单次成功不构成技能，至少 ``min_support`` 次同类成功才生成候选；
* 沙箱没过、或安全评估没过，候选只能停在 DRAFT；
* 生成器永远不能授予新权限——候选的权限集合为空，发布时仍受注册中心基线约束。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol

from packages.skill_sdk import SkillManifest, SkillPackage, SkillRecord, SkillRegistry

_SLUG = re.compile(r"[^a-z0-9]+")


class SandboxRejected(RuntimeError):
    """沙箱测试未通过，候选不能进入评审。"""


class SecurityReviewFailed(RuntimeError):
    """自动安全评估未通过。"""


@dataclass(frozen=True, slots=True)
class Experience:
    """一次执行沉淀下来的经验；``signature`` 是可复用的能力指纹。"""

    run_id: str
    tenant_id: str
    signature: str
    success: bool
    objective: str = ""
    tool_sequence: tuple[str, ...] = ()
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.run_id or not self.signature:
            raise ValueError("experience requires run_id and signature")


@dataclass(frozen=True, slots=True)
class SandboxResult:
    passed: bool
    notes: str = ""


class SandboxRunner(Protocol):
    def run(self, package: SkillPackage) -> SandboxResult: ...


@dataclass(frozen=True, slots=True)
class Candidate:
    signature: str
    manifest: SkillManifest
    supporting_runs: tuple[str, ...]
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "signature": self.signature,
            "name": self.manifest.name,
            "version": self.manifest.version,
            "supporting_runs": list(self.supporting_runs),
            "notes": self.notes,
        }


@dataclass
class StaticSandbox:
    """声明式沙箱：检查入口文件存在、包内无凭据。"""

    def run(self, package: SkillPackage) -> SandboxResult:
        if package.manifest.entrypoint and package.manifest.entrypoint not in package.files:
            return SandboxResult(False, "entrypoint missing from package")
        try:
            package.assert_no_secrets()
        except Exception as error:  # noqa: BLE001 - 沙箱要如实回报失败原因
            return SandboxResult(False, str(error))
        return SandboxResult(True, "static checks passed")


class SkillEngine:
    def __init__(self, registry: SkillRegistry, sandbox: SandboxRunner | None = None,
                 *, min_support: int = 2) -> None:
        if min_support < 1:
            raise ValueError("min_support must be >= 1")
        self.registry = registry
        self.sandbox = sandbox or StaticSandbox()
        self.min_support = min_support
        self._evidence: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, Candidate] = {}

    def learn(self, experiences: Iterable[Experience]) -> list[Candidate]:
        grouped: dict[tuple[str, str], list[Experience]] = {}
        for experience in experiences:
            if not experience.success:
                continue
            grouped.setdefault((experience.tenant_id, experience.signature), []).append(experience)

        candidates: list[Candidate] = []
        for (tenant_id, signature), runs in sorted(grouped.items()):
            if len(runs) < self.min_support:
                continue
            name = self._skill_name(signature, tenant_id)
            if self.registry.exists(name):
                continue
            tools = sorted({tool for run in runs for tool in run.tool_sequence})
            manifest = SkillManifest(
                name=name,
                version="0.1.0",
                description=f"由 {len(runs)} 次成功执行沉淀：{signature}",
                scope="personal",
                tools=tuple(tools),
                permissions=(),
                risk_level=1,
            )
            candidate = Candidate(
                signature=signature,
                manifest=manifest,
                supporting_runs=tuple(run.run_id for run in runs),
                notes="candidate skill; requires sandbox, security review and human approval",
            )
            self._pending[name] = candidate
            candidates.append(candidate)
        return candidates

    def promote(self, candidate: Candidate, package: SkillPackage, *, security_ok: bool) -> SkillRecord:
        """沙箱 + 安全评估通过后进入 REVIEWING，仍然不能自动发布。"""
        if package.manifest.name != candidate.manifest.name:
            raise ValueError("package manifest does not match the candidate")
        if not security_ok:
            raise SecurityReviewFailed(f"security review failed for {candidate.manifest.name}")

        result = self.sandbox.run(package)
        if not result.passed:
            raise SandboxRejected(f"{candidate.manifest.name}: {result.notes}")

        record = self.registry.register(package)
        self.registry.transition(record.manifest.name, "TESTING")
        self.registry.transition(record.manifest.name, "REVIEWING")
        self._evidence[record.manifest.name] = {
            "tests_passed": True,
            "security_review": True,
            "sandbox_notes": result.notes,
            "supporting_runs": list(candidate.supporting_runs),
        }
        return record

    def publish(self, name: str, *, reviewer: str) -> SkillRecord:
        evidence = self._evidence.get(name)
        if evidence is None:
            raise KeyError(f"no review evidence recorded for {name}")
        return self.registry.publish(name, reviewer=reviewer, evidence=evidence)

    def _skill_name(self, signature: str, tenant_id: str) -> str:
        slug = _SLUG.sub("-", signature.strip().lower()).strip("-")[:40] or "skill"
        digest = hashlib.sha1(tenant_id.encode()).hexdigest()[:6]
        return f"auto-{slug}-{digest}"
