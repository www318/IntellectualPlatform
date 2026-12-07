"""Skill Version 静态验证（E2E-06-06）。

验证只读数据库与版本快照，不调用模型：

* **critical**：内容指纹、父版本链、作用域目标、内容结构；
* **advisory**：required_tools 是否仍存在于工具注册表、发布状态与验证状态是否一致。

每次验证都追加一条 ``skill_version_evaluations`` 记录，不修改版本本身。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from services.skill_learning import domain, versioning

_NAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,119}$")
_MAX_CONTENT = 20000
_CRITICAL = ("hash_integrity", "parent_lineage", "scope_target", "content_structure")
#: 候选发布预检只检查与目标无关的项；父链和指纹在版本写入时才有意义。
_PREFLIGHT = ("scope_target", "content_structure")


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _tools(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return domain.required_tools(value)


def _load_version(db, tenant_id: str, skill_id: str, version: int):
    return db.execute(
        "SELECT * FROM skill_versions WHERE tenant_id=? AND skill_id=? AND version=?",
        (tenant_id, skill_id, int(version)),
    ).fetchone()


def _content_check(document: dict[str, Any]) -> dict[str, Any]:
    name = _text(document.get("name"))
    content = _text(document.get("content"))
    name_ok = bool(_NAME.match(name))
    length_ok = 0 < len(content) <= _MAX_CONTENT
    return {
        "passed": name_ok and length_ok,
        "name_ok": name_ok,
        "content_length": len(content),
        "max_content_length": _MAX_CONTENT,
    }


def _scope_check(db, tenant_id: str, document: dict[str, Any]) -> dict[str, Any]:
    scope = _text(document.get("scope")) or "enterprise"
    owner = document.get("owner_user_id")
    agent = document.get("agent_id")
    department = document.get("department_id")
    project = document.get("project_id")
    reason = ""
    passed = False
    if scope in {"enterprise", "public"}:
        passed = not any((owner, agent, department, project))
        reason = "" if passed else "enterprise/public scope must not bind a target"
    elif scope == "personal":
        passed = bool(owner) and db.execute(
            "SELECT 1 FROM users WHERE id=? AND tenant_id=?", (str(owner), tenant_id)
        ).fetchone() is not None
        reason = "" if passed else "owner_user_id is not a user of this tenant"
    elif scope == "agent":
        passed = bool(agent) and db.execute(
            "SELECT 1 FROM agent_definitions WHERE id=? AND tenant_id=?",
            (str(agent), tenant_id),
        ).fetchone() is not None
        reason = "" if passed else "agent_id is not an Agent of this tenant"
    elif scope == "department":
        passed = bool(department) and db.execute(
            "SELECT 1 FROM departments WHERE id=? AND tenant_id=?",
            (str(department), tenant_id),
        ).fetchone() is not None
        reason = "" if passed else "department_id is not a department of this tenant"
    elif scope == "project":
        passed = bool(project) and db.execute(
            "SELECT 1 FROM projects WHERE id=? AND tenant_id=?",
            (str(project), tenant_id),
        ).fetchone() is not None
        reason = "" if passed else "project_id is not a project of this tenant"
    else:
        reason = "unsupported scope"
    return {"passed": passed, "scope": scope, "reason": reason}


def _parent_check(db, tenant_id: str, row) -> dict[str, Any]:
    version = int(row["version"])
    parent = row["parent_version_id"]
    if version <= 1:
        return {
            "passed": parent is None, "version": version,
            "parent_version_id": str(parent) if parent else None,
            "reason": "" if parent is None else "version 1 must not have a parent",
        }
    if not parent:
        return {
            "passed": False, "version": version, "parent_version_id": None,
            "reason": "missing parent_version_id",
        }
    parent_row = db.execute(
        "SELECT version FROM skill_versions WHERE tenant_id=? AND skill_id=? AND id=?",
        (tenant_id, str(row["skill_id"]), str(parent)),
    ).fetchone()
    passed = parent_row is not None and int(parent_row["version"]) == version - 1
    return {
        "passed": passed, "version": version, "parent_version_id": str(parent),
        "reason": "" if passed else "parent must be the immediately previous version",
    }


def _hash_check(db, tenant_id: str, row) -> dict[str, Any]:
    tools = _tools(row["required_tools"])
    document = {
        "name": row["name"], "description": row["description"],
        "content": row["content"], "scope": row["scope"],
        "project_id": row["project_id"],
    }
    expected = domain.content_hash(tools=tools, **document)
    stored = _text(row["content_hash"])
    source = "version_snapshot"
    if expected != stored and not tools:
        legacy = versioning.skill_required_tools(db, tenant_id, str(row["skill_id"]))
        if legacy:
            expected = domain.content_hash(tools=legacy, **document)
            source = "legacy_manifest"
    return {
        "passed": expected == stored,
        "stored": stored,
        "expected": expected,
        "tool_source": source,
        "required_tools": tools,
    }


def _known_tools_check(db, tenant_id: str, tools: list[str]) -> dict[str, Any]:
    unknown = [
        tool for tool in tools
        if db.execute(
            "SELECT 1 FROM tool_definitions WHERE tenant_id=? AND name=? AND enabled=TRUE",
            (tenant_id, tool),
        ).fetchone() is None
    ]
    return {"passed": not unknown, "unknown": unknown, "advisory": True}


def _verdict(checks: dict[str, Any], required: tuple[str, ...]) -> tuple[str, float]:
    passed = all(bool(checks[name]["passed"]) for name in required)
    score = round(sum(1 for name in required if checks[name]["passed"]) / len(required), 3)
    return ("passed" if passed else "failed"), score


def _view(row) -> dict[str, Any]:
    item = dict(row)
    for key in ("id", "tenant_id", "skill_id", "version_id", "evaluator_id"):
        item[key] = str(item[key]) if item.get(key) else None
    checks = item.get("checks") or {}
    if isinstance(checks, str):
        try:
            checks = json.loads(checks)
        except ValueError:
            checks = {}
    item["checks"] = checks
    try:
        item["score"] = float(item.get("score") or 0.0)
    except (TypeError, ValueError):
        item["score"] = 0.0
    item["version"] = int(item.get("version") or 0)
    created = item.get("created_at")
    if isinstance(created, datetime):
        item["created_at"] = created.astimezone(UTC).isoformat()
    return item


def evaluate_version(
    db,
    tenant_id: str,
    skill_id: str,
    version: int,
    *,
    evaluator_id: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """验证一个已存在的版本并追加评估记录。"""
    row = _load_version(db, tenant_id, skill_id, version)
    if row is None:
        raise LookupError("skill version not found")
    tools = _tools(row["required_tools"])
    checks = {
        "hash_integrity": _hash_check(db, tenant_id, row),
        "parent_lineage": _parent_check(db, tenant_id, row),
        "scope_target": _scope_check(db, tenant_id, dict(row)),
        "content_structure": _content_check(dict(row)),
        "required_tools_known": _known_tools_check(db, tenant_id, tools),
        "status_consistency": {
            "passed": not (
                str(row["status"]) == "published"
                and str(row["validation_status"]) != "passed"
            ),
            "status": str(row["status"]),
            "validation_status": str(row["validation_status"]),
            "advisory": True,
        },
    }
    verdict, score = _verdict(checks, _CRITICAL)
    evaluation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO skill_version_evaluations("
        "id,tenant_id,skill_id,version_id,version,content_hash,verdict,score,checks,"
        "evaluator_id,note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            evaluation_id, tenant_id, skill_id, str(row["id"]), int(row["version"]),
            str(row["content_hash"]), verdict, score, checks, evaluator_id,
            (note or "")[:500],
        ),
    )
    return get_evaluation(db, tenant_id, evaluation_id)


def record(db, tenant_id: str, skill_id: str, version: int, **kwargs) -> dict[str, Any]:
    """``versioning.snapshot`` 的写入后验证入口。"""
    return evaluate_version(db, tenant_id, skill_id, version, **kwargs)


def preflight(db, tenant_id: str, document: dict[str, Any]) -> dict[str, Any]:
    """候选发布前验证；不写版本、不写评估记录。"""
    checks = {
        "scope_target": _scope_check(db, tenant_id, document),
        "content_structure": _content_check(document),
        "required_tools_known": _known_tools_check(
            db, tenant_id, _tools(document.get("required_tools")),
        ),
    }
    verdict, score = _verdict(checks, _PREFLIGHT)
    return {"verdict": verdict, "score": score, "checks": checks}


def get_evaluation(db, tenant_id: str, evaluation_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM skill_version_evaluations WHERE id=? AND tenant_id=?",
        (evaluation_id, tenant_id),
    ).fetchone()
    return _view(row) if row else None


def latest_for_version(db, tenant_id: str, skill_id: str, version: int) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM skill_version_evaluations "
        "WHERE tenant_id=? AND skill_id=? AND version=? "
        "ORDER BY created_at DESC, id DESC LIMIT 1",
        (tenant_id, skill_id, int(version)),
    ).fetchone()
    return _view(row) if row else None


def list_evaluations(
    db, tenant_id: str, skill_id: str, version: int, limit: int = 50,
) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM skill_version_evaluations "
        "WHERE tenant_id=? AND skill_id=? AND version=? "
        "ORDER BY created_at DESC, id DESC LIMIT ?",
        (tenant_id, skill_id, int(version), max(1, min(int(limit), 200))),
    ).fetchall()
    return [_view(row) for row in rows]
