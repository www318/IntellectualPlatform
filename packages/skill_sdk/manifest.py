"""IPX Skills 的技能包与生命周期（文档 §10.1–§10.3）。

Skill 是可复用的企业资产，也是最容易变成越权后门的载体。因此这里强制：

* 包内不能出现明文密钥（API Key、私钥、密码）；
* 自动生成或人工提交的技能都只是候选，发布必须经过评审证据；
* 发布时声明的权限不得超出基线——技能不能靠「发布」给自己扩权。
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

SCOPES = frozenset({"personal", "department", "enterprise"})
STATUSES = frozenset({"DRAFT", "TESTING", "REVIEWING", "PUBLISHED", "DEPRECATED", "ARCHIVED"})

TRANSITIONS: dict[str, frozenset[str]] = {
    "DRAFT": frozenset({"TESTING", "ARCHIVED"}),
    "TESTING": frozenset({"REVIEWING", "DRAFT", "ARCHIVED"}),
    "REVIEWING": frozenset({"PUBLISHED", "DRAFT", "ARCHIVED"}),
    "PUBLISHED": frozenset({"DEPRECATED"}),
    "DEPRECATED": frozenset({"ARCHIVED", "PUBLISHED"}),
    "ARCHIVED": frozenset(),
}

_NAME = re.compile(r"^[a-z][a-z0-9-]{1,63}$")
_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_PERMISSION = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$")

SECRET_PATTERNS: dict[str, re.Pattern[str]] = {
    "openai_key": re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    "aws_access_key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private_key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "generic_credential": re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|client[_-]?secret|password)\b\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"
    ),
}


class SkillValidationError(ValueError):
    pass


class SkillPermissionError(PermissionError):
    """技能试图获得基线之外的权限。"""


class SkillStateError(RuntimeError):
    """非法的生命周期迁移。"""


def scan_secrets(text: str) -> list[str]:
    """返回命中的凭据类型，而不是原文——避免把密钥写进日志。"""
    return sorted({label for label, pattern in SECRET_PATTERNS.items() if pattern.search(text)})


def parse_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """解析 SKILL.md 的 YAML 子集：标量、行内列表、缩进列表。

    只支持这些形态是刻意的：技能元数据应当简单到能被静态审查。
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise SkillValidationError("SKILL.md must start with '---' front matter")
    try:
        end = next(index for index in range(1, len(lines)) if lines[index].strip() == "---")
    except StopIteration as error:
        raise SkillValidationError("SKILL.md front matter is not terminated") from error

    data: dict[str, Any] = {}
    list_key: str | None = None
    for raw in lines[1:end]:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if list_key is None:
                raise SkillValidationError("list item without a key")
            data[list_key].append(_scalar(stripped[2:]))
            continue
        if ":" not in stripped:
            raise SkillValidationError(f"invalid front matter line: {stripped[:60]}")
        key, _, value = stripped.partition(":")
        key, value = key.strip(), value.strip()
        if value.startswith("[") and value.endswith("]"):
            data[key] = [_scalar(item) for item in value[1:-1].split(",") if item.strip()]
            list_key = None
        elif value == "":
            data[key] = []
            list_key = key
        else:
            data[key] = _scalar(value)
            list_key = None
    return data, "\n".join(lines[end + 1:])


def _scalar(value: str) -> str:
    return value.strip().strip("\"'")


@dataclass(frozen=True, slots=True)
class SkillManifest:
    name: str
    version: str
    description: str = ""
    entrypoint: str = ""
    scope: str = "personal"
    owner: str = ""
    tools: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    risk_level: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _NAME.match(self.name):
            raise SkillValidationError("skill name must be lower-kebab-case, 2..64 chars")
        if not _SEMVER.match(self.version):
            raise SkillValidationError("skill version must be semver, e.g. 1.0.0")
        if self.scope not in SCOPES:
            raise SkillValidationError(f"unsupported scope: {self.scope}")
        if not 0 <= self.risk_level <= 3:
            raise SkillValidationError("risk_level must be within 0..3")
        for permission in self.permissions:
            if not _PERMISSION.match(permission):
                raise SkillValidationError(f"permission must look like '<resource>:<action>': {permission}")
        if self.entrypoint and (self.entrypoint.startswith("/") or ".." in self.entrypoint):
            raise SkillValidationError("entrypoint must be a relative path inside the package")


class SkillPackage:
    """一个技能包：``SKILL.md`` + manifest 声明的脚本与引用文件。"""

    def __init__(self, manifest: SkillManifest, files: Mapping[str, str]) -> None:
        self.manifest = manifest
        self.files = dict(files)

    @classmethod
    def from_files(cls, files: Mapping[str, str]) -> SkillPackage:
        if "SKILL.md" not in files:
            raise SkillValidationError("package must contain SKILL.md")
        for path in files:
            if path.startswith("/") or ".." in posixpath.normpath(path).split("/"):
                raise SkillValidationError(f"package path escapes the package root: {path}")
        header, _body = parse_front_matter(files["SKILL.md"])
        try:
            manifest = SkillManifest(
                name=str(header["name"]),
                version=str(header["version"]),
                description=str(header.get("description", "")),
                entrypoint=str(header.get("entrypoint", "")),
                scope=str(header.get("scope", "personal")),
                owner=str(header.get("owner", "")),
                tools=tuple(header.get("tools") or ()),
                permissions=tuple(header.get("permissions") or ()),
                inputs=tuple(header.get("inputs") or ()),
                outputs=tuple(header.get("outputs") or ()),
                risk_level=int(header.get("risk_level", 0)),
            )
        except KeyError as error:
            raise SkillValidationError(f"SKILL.md requires '{error.args[0]}'") from error
        if manifest.entrypoint and manifest.entrypoint not in files:
            raise SkillValidationError(f"entrypoint '{manifest.entrypoint}' is missing from the package")
        return cls(manifest=manifest, files=dict(files))

    def assert_no_secrets(self) -> None:
        for path, content in self.files.items():
            findings = scan_secrets(content)
            if findings:
                raise SkillPermissionError(f"package file {path} contains credentials: {findings}")


@dataclass
class SkillRecord:
    manifest: SkillManifest
    status: str = "DRAFT"
    reviewer: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)


class SkillRegistry:
    """注册中心 + 生命周期守卫。"""

    def __init__(self, *, permission_baseline: Iterable[str] = ()) -> None:
        self.permission_baseline = frozenset(permission_baseline)
        self._skills: dict[str, SkillRecord] = {}

    def register(self, package: SkillPackage | SkillManifest) -> SkillRecord:
        if isinstance(package, SkillPackage):
            package.assert_no_secrets()
            manifest = package.manifest
        else:
            manifest = package
        if manifest.name in self._skills:
            raise SkillValidationError(f"skill already registered: {manifest.name}")
        record = SkillRecord(manifest=manifest)
        record.history.append({"status": "DRAFT", "reviewer": ""})
        self._skills[manifest.name] = record
        return record

    def get(self, name: str) -> SkillRecord:
        record = self._skills.get(name)
        if record is None:
            raise KeyError(f"unknown skill: {name}")
        return record

    def exists(self, name: str) -> bool:
        return name in self._skills

    def names(self) -> list[str]:
        return sorted(self._skills)

    def transition(self, name: str, target: str, *, reviewer: str = "") -> SkillRecord:
        if target not in STATUSES:
            raise SkillStateError(f"unknown status: {target}")
        record = self.get(name)
        if target not in TRANSITIONS[record.status]:
            raise SkillStateError(f"cannot move skill {name} from {record.status} to {target}")
        if target == "PUBLISHED":
            raise SkillStateError("use publish() with review evidence to publish a skill")
        record.status = target
        record.reviewer = reviewer or record.reviewer
        record.history.append({"status": target, "reviewer": record.reviewer})
        return record

    def publish(self, name: str, *, reviewer: str, evidence: Mapping[str, Any]) -> SkillRecord:
        """发布候选技能：必须有测试与安全评审证据，且不得扩权。"""
        record = self.get(name)
        if record.status != "REVIEWING":
            raise SkillStateError(f"skill {name} must be REVIEWING before publish, currently {record.status}")
        if not reviewer.strip():
            raise SkillPermissionError("publish requires a human reviewer")
        if not evidence.get("tests_passed") or not evidence.get("security_review"):
            raise SkillPermissionError("publish requires tests_passed and security_review evidence")
        extra = set(record.manifest.permissions) - self.permission_baseline
        if extra:
            raise SkillPermissionError(f"skill requests permissions outside the baseline: {sorted(extra)}")
        record.status = "PUBLISHED"
        record.reviewer = reviewer
        record.history.append({"status": "PUBLISHED", "reviewer": reviewer,
                               "evidence": dict(evidence)})
        return record

    def by_status(self, status: str) -> list[SkillRecord]:
        return [record for record in self._skills.values() if record.status == status]
