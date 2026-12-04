"""KG-02 本体（Ontology）管理：版本化的实体类型与关系类型。

本体是知识图谱的「可允许词表」：实体必须属于已声明的类型，关系只能连接
声明过的两端类型。它不复制实体数据，只提供写入校验与追溯依据。

版本语义：
- 同名本体允许多个版本，历史版本保留；
- 同一时刻最多一个 ``ACTIVE`` 版本（数据库部分唯一索引兜底）；
- 新版本先以 ``DRAFT`` 创建，显式激活后才生效；
- 所有变更写入 ``kg_governance_audit``，与实体合并共用一条审计时间线。

Schema 形状（顶层只允许 entity_types / relation_types / metadata）::

    {
      "entity_types": {
        "PERSON": {
          "label": "人员",
          "description": "组织内自然人",
          "attributes": {"title": {"type": "string", "required": false}}
        }
      },
      "relation_types": {
        "REPORTS_TO": {"source_types": ["PERSON"], "target_types": ["PERSON"]}
      }
    }
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from typing import Any, Mapping

#: 本体名是稳定标识，不允许中文或空格；改名等于新建另一套本体。
ONTOLOGY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
#: 类型名沿用现有谓词风格（大写拉丁）并允许中文，便于中文业务词表。
TYPE_NAME_RE = re.compile(r"^[A-Za-z\u4e00-\u9fff][A-Za-z0-9_\-\u4e00-\u9fff]{0,63}$")

ATTRIBUTE_TYPES = frozenset(
    {"string", "integer", "number", "boolean", "date", "datetime", "json", "array"}
)
_TOP_LEVEL_KEYS = frozenset({"entity_types", "relation_types", "metadata"})
_TYPE_DEF_KEYS = frozenset({"label", "description", "attributes"})
_RELATION_DEF_KEYS = frozenset({"label", "description", "source_types", "target_types", "attributes"})
_ATTRIBUTE_KEYS = frozenset({"type", "required", "description", "enum", "default"})


def _name(value: str) -> str:
    name = str(value or "").strip()
    if not ONTOLOGY_NAME_RE.match(name):
        raise ValueError(
            "ontology name must start with a letter or digit and contain only "
            "letters, digits, '.', '_' or '-' (max 120)"
        )
    return name


def _type_name(value: str, where: str) -> str:
    name = str(value or "").strip()
    if not TYPE_NAME_RE.match(name):
        raise ValueError(f"{where}: invalid type name {value!r}")
    return name


def _attributes(raw: Any, where: str) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError(f"{where}: attributes must be an object")
    result: dict[str, Any] = {}
    for key, definition in raw.items():
        attribute = _type_name(key, f"{where}.attributes")
        if not isinstance(definition, Mapping):
            raise ValueError(f"{where}.{attribute}: attribute definition must be an object")
        unknown = set(definition) - _ATTRIBUTE_KEYS
        if unknown:
            raise ValueError(f"{where}.{attribute}: unsupported keys {sorted(unknown)}")
        kind = str(definition.get("type") or "string").strip().lower()
        if kind not in ATTRIBUTE_TYPES:
            raise ValueError(f"{where}.{attribute}: unsupported attribute type {kind!r}")
        required = definition.get("required", False)
        if not isinstance(required, bool):
            raise ValueError(f"{where}.{attribute}: required must be a boolean")
        normalized: dict[str, Any] = {"type": kind, "required": required}
        if definition.get("description"):
            normalized["description"] = str(definition["description"])
        if definition.get("enum") is not None:
            enum = definition["enum"]
            if not isinstance(enum, list) or not enum:
                raise ValueError(f"{where}.{attribute}: enum must be a non-empty list")
            normalized["enum"] = list(enum)
        if "default" in definition:
            normalized["default"] = definition["default"]
        result[attribute] = normalized
    return result


def _endpoint_types(raw: Any, where: str, declared: set[str]) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{where}: must be a list of entity type names")
    result: list[str] = []
    for value in raw:
        name = _type_name(value, where)
        if name != "*" and name not in declared:
            raise ValueError(f"{where}: unknown entity type {name!r}")
        result.append(name)
    return result


def validate_schema(schema: Mapping[str, Any] | None) -> dict[str, Any]:
    """校验并归一化本体草稿；错误以 ``ValueError`` 抛出，路由层映射为 422。"""
    if schema is None:
        schema = {}
    if not isinstance(schema, Mapping):
        raise ValueError("ontology schema must be an object")
    unknown = set(schema) - _TOP_LEVEL_KEYS
    if unknown:
        raise ValueError(f"unsupported top-level keys {sorted(unknown)}")

    raw_entity_types = schema.get("entity_types")
    if raw_entity_types is None:
        raw_entity_types = {}
    if not isinstance(raw_entity_types, Mapping):
        raise ValueError("entity_types must be an object")
    entity_types: dict[str, Any] = {}
    for key, definition in raw_entity_types.items():
        name = _type_name(key, "entity_types")
        if not isinstance(definition, Mapping):
            raise ValueError(f"entity_types.{name}: definition must be an object")
        unknown = set(definition) - _TYPE_DEF_KEYS
        if unknown:
            raise ValueError(f"entity_types.{name}: unsupported keys {sorted(unknown)}")
        normalized = {"attributes": _attributes(definition.get("attributes"), f"entity_types.{name}")}
        if definition.get("label"):
            normalized["label"] = str(definition["label"])
        if definition.get("description"):
            normalized["description"] = str(definition["description"])
        entity_types[name] = normalized

    raw_relation_types = schema.get("relation_types")
    if raw_relation_types is None:
        raw_relation_types = {}
    if not isinstance(raw_relation_types, Mapping):
        raise ValueError("relation_types must be an object")
    relation_types: dict[str, Any] = {}
    for key, definition in raw_relation_types.items():
        name = _type_name(key, "relation_types")
        if not isinstance(definition, Mapping):
            raise ValueError(f"relation_types.{name}: definition must be an object")
        unknown = set(definition) - _RELATION_DEF_KEYS
        if unknown:
            raise ValueError(f"relation_types.{name}: unsupported keys {sorted(unknown)}")
        normalized = {
            "source_types": _endpoint_types(
                definition.get("source_types"), f"relation_types.{name}.source_types", set(entity_types)
            ),
            "target_types": _endpoint_types(
                definition.get("target_types"), f"relation_types.{name}.target_types", set(entity_types)
            ),
            "attributes": _attributes(definition.get("attributes"), f"relation_types.{name}"),
        }
        if definition.get("label"):
            normalized["label"] = str(definition["label"])
        if definition.get("description"):
            normalized["description"] = str(definition["description"])
        relation_types[name] = normalized

    result: dict[str, Any] = {"entity_types": entity_types, "relation_types": relation_types}
    metadata = schema.get("metadata")
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise ValueError("metadata must be an object")
        if metadata:
            result["metadata"] = dict(metadata)
    return result


def _decode_schema(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value or "{}")
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _record(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "tenant_id": str(row["tenant_id"]),
        "name": row["name"],
        "version": int(row["version"]),
        "schema": _decode_schema(row["schema_json"]),
        "status": row["status"],
        "created_by": str(row["created_by"]) if row["created_by"] else None,
        "created_at": _iso(row["created_at"]),
    }


_COLUMNS = "id,tenant_id,name,version,schema_json,status,created_by,created_at"


def _rows_for_name(db, tenant_id: str, name: str):
    return db.execute(
        f"SELECT {_COLUMNS} FROM kg_ontologies WHERE tenant_id=? AND name=? ORDER BY version DESC",
        (tenant_id, name),
    ).fetchall()


def list_ontologies(db, tenant_id: str) -> list[dict[str, Any]]:
    """按名称聚合：最新版本、当前激活版本与类型数量。"""
    rows = db.execute(
        f"SELECT {_COLUMNS} FROM kg_ontologies WHERE tenant_id=? ORDER BY name, version DESC",
        (tenant_id,),
    ).fetchall()
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        record = _record(row)
        entry = grouped.setdefault(record["name"], {
            "name": record["name"],
            "latest_version": 0,
            "active_version": None,
            "versions": 0,
            "entity_types": 0,
            "relation_types": 0,
            "updated_at": None,
            "latest_record": None,
            "active_record": None,
        })
        entry["versions"] += 1
        entry["latest_version"] = max(entry["latest_version"], record["version"])
        latest = entry["latest_record"]
        if latest is None or record["version"] > latest["version"]:
            entry["latest_record"] = record
        if row["status"] == "ACTIVE":
            entry["active_record"] = record
            entry["active_version"] = record["version"]
        created = record["created_at"] or ""
        if entry["updated_at"] is None or created > entry["updated_at"]:
            entry["updated_at"] = created
    for entry in grouped.values():
        # 无激活版本时用最新版本的类型数量做展示，active_version 仍为 None。
        source = entry.pop("active_record") or entry.pop("latest_record")
        entry["entity_types"] = len(source["schema"].get("entity_types") or {})
        entry["relation_types"] = len(source["schema"].get("relation_types") or {})
    return list(grouped.values())


def get_version(db, tenant_id: str, name: str, version: int) -> dict[str, Any] | None:
    row = db.execute(
        f"SELECT {_COLUMNS} FROM kg_ontologies WHERE tenant_id=? AND name=? AND version=?",
        (tenant_id, name, version),
    ).fetchone()
    return _record(row) if row else None


def get_ontology(db, tenant_id: str, name: str) -> dict[str, Any] | None:
    """返回某本体的全部版本；不存在时返回 ``None``。"""
    rows = _rows_for_name(db, tenant_id, name)
    if not rows:
        return None
    records = [_record(row) for row in rows]
    active = next((item["version"] for item in records if item["status"] == "ACTIVE"), None)
    return {
        "name": name,
        "active_version": active,
        "latest_version": max(item["version"] for item in records),
        "versions": records,
    }


def _audit(
    db,
    tenant_id: str,
    action: str,
    target_id: str,
    actor_id: str | None,
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    reason: str = "",
) -> None:
    db.execute(
        "INSERT INTO kg_governance_audit"
        "(id,tenant_id,action,target_type,target_id,actor_id,before_json,after_json,reason) "
        "VALUES(?,?,?,'ontology',?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, action, target_id, actor_id,
            json.dumps(dict(before), ensure_ascii=False),
            json.dumps(dict(after), ensure_ascii=False),
            reason,
        ),
    )


def _retire_active(db, tenant_id: str, name: str) -> dict[str, Any]:
    rows = db.execute(
        f"SELECT {_COLUMNS} FROM kg_ontologies WHERE tenant_id=? AND name=? AND status='ACTIVE'",
        (tenant_id, name),
    ).fetchall()
    before: dict[str, Any] = {}
    for row in rows:
        db.execute(
            "UPDATE kg_ontologies SET status='RETIRED' WHERE tenant_id=? AND id=?",
            (tenant_id, row["id"]),
        )
        before = _record(row)
    return before


def create_version(
    db,
    tenant_id: str,
    name: str,
    schema: Mapping[str, Any] | None,
    *,
    created_by: str | None = None,
    activate: bool = False,
    reason: str = "",
) -> dict[str, Any]:
    """追加一个新版本；``activate=True`` 时同步退役旧激活版本。"""
    name = _name(name)
    normalized = validate_schema(schema)
    row = db.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 AS version FROM kg_ontologies "
        "WHERE tenant_id=? AND name=?",
        (tenant_id, name),
    ).fetchone()
    version = int(row["version"])
    ontology_id = str(uuid.uuid4())
    status = "ACTIVE" if activate else "DRAFT"

    before: dict[str, Any] = {}
    if activate:
        before = _retire_active(db, tenant_id, name)

    db.execute(
        "INSERT INTO kg_ontologies(id,tenant_id,name,version,schema_json,status,created_by) "
        "VALUES(?,?,?,?,?,?,?)",
        (ontology_id, tenant_id, name, version, json.dumps(normalized, ensure_ascii=False), status, created_by),
    )
    created = get_version(db, tenant_id, name, version)
    assert created is not None
    _audit(db, tenant_id, "ontology.version.create", ontology_id, created_by, {}, created, reason)
    if activate:
        _audit(db, tenant_id, "ontology.version.activate", ontology_id, created_by, before, created, reason)
    return created


def activate_version(
    db,
    tenant_id: str,
    name: str,
    version: int,
    *,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any] | None:
    """把指定版本设为唯一激活版本；目标不存在时返回 ``None``。"""
    target = get_version(db, tenant_id, name, version)
    if target is None:
        return None
    if target["status"] == "ACTIVE":
        return target
    before = _retire_active(db, tenant_id, name)
    db.execute(
        "UPDATE kg_ontologies SET status='ACTIVE' WHERE tenant_id=? AND name=? AND version=?",
        (tenant_id, name, version),
    )
    activated = get_version(db, tenant_id, name, version)
    assert activated is not None
    _audit(
        db, tenant_id, "ontology.version.activate", activated["id"], actor_id,
        before, activated, reason,
    )
    return activated


def retire_version(
    db,
    tenant_id: str,
    name: str,
    version: int,
    *,
    actor_id: str | None = None,
    reason: str = "",
) -> dict[str, Any] | None:
    """退役指定版本；退役激活版本会留下「无激活版本」状态，由管理员再激活。"""
    target = get_version(db, tenant_id, name, version)
    if target is None:
        return None
    if target["status"] != "RETIRED":
        db.execute(
            "UPDATE kg_ontologies SET status='RETIRED' WHERE tenant_id=? AND name=? AND version=?",
            (tenant_id, name, version),
        )
        retired = get_version(db, tenant_id, name, version)
        assert retired is not None
        _audit(
            db, tenant_id, "ontology.version.retire", retired["id"], actor_id,
            target, retired, reason,
        )
        return retired
    return target


def diff_schemas(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """结构差异：类型增删改与属性级增删改。"""

    def section(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, list[str]]:
        return {
            "added": sorted(set(new) - set(old)),
            "removed": sorted(set(old) - set(new)),
            "changed": sorted(key for key in set(old) & set(new) if old[key] != new[key]),
        }

    result: dict[str, Any] = {}
    attributes: dict[str, Any] = {}
    for kind in ("entity_types", "relation_types"):
        old_types = before.get(kind) or {}
        new_types = after.get(kind) or {}
        result[kind] = section(old_types, new_types)
        for name in sorted(set(old_types) & set(new_types)):
            old_attributes = old_types[name].get("attributes") or {}
            new_attributes = new_types[name].get("attributes") or {}
            delta = section(old_attributes, new_attributes)
            if any(delta.values()):
                attributes[f"{kind}.{name}"] = delta
    result["attributes"] = attributes
    return result


def diff_versions(db, tenant_id: str, name: str, from_version: int, to_version: int) -> dict[str, Any] | None:
    before = get_version(db, tenant_id, name, from_version)
    after = get_version(db, tenant_id, name, to_version)
    if before is None or after is None:
        return None
    return {
        "name": name,
        "from_version": from_version,
        "to_version": to_version,
        "before_status": before["status"],
        "after_status": after["status"],
        "diff": diff_schemas(before["schema"], after["schema"]),
    }


def active_schema(db, tenant_id: str, name: str) -> dict[str, Any] | None:
    """当前激活本体的 schema；供构建与写入校验使用。"""
    row = db.execute(
        "SELECT schema_json FROM kg_ontologies WHERE tenant_id=? AND name=? AND status='ACTIVE' "
        "ORDER BY version DESC LIMIT 1",
        (tenant_id, name),
    ).fetchone()
    return _decode_schema(row["schema_json"]) if row else None


__all__ = [
    "ATTRIBUTE_TYPES",
    "activate_version",
    "active_schema",
    "create_version",
    "diff_schemas",
    "diff_versions",
    "get_ontology",
    "get_version",
    "list_ontologies",
    "retire_version",
    "validate_schema",
]
