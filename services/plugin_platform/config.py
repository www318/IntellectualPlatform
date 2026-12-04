"""插件配置引擎（PLG-04）。

Schema 驱动：写入前按 manifest 的 ``config_schema`` 校验（Draft 2020-12），
带版本、可回滚、可激活。凭证不是值，是引用：

    {"credentials": {"token": {"$secret": "GITHUB_ACCESS_TOKEN"}}}

数据库只保存引用；真实值在**运行时调用点**通过
``services.api.secrets.secret()``（``<NAME>_FILE`` 文件注入）展开，
永不明文落库、永不在 API 响应中回显（回显时降级为 ``{"$secret", "$set"}``）。
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Any, Callable, Mapping

from jsonschema import Draft202012Validator

#: secret 引用的形状与名称规则（与 V054 环境变量引用约定一致）。
SECRET_REF_KEY = "$secret"
SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")


class ConfigError(ValueError):
    """配置校验失败；``errors`` 聚合逐条问题。"""

    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("; ".join(errors) if errors else "invalid config")


def _walk_secret_refs(
    values: Any, path: str, errors: list[str],
) -> list[tuple[str, str]]:
    """递归找 secret 引用；返回 (路径, 名称)，同时收集形状错误。"""
    found: list[tuple[str, str]] = []
    if isinstance(values, Mapping):
        if SECRET_REF_KEY in values:
            extra = set(values) - {SECRET_REF_KEY}
            if extra:
                errors.append(
                    f"{path}: a secret reference may only contain "
                    f"'{SECRET_REF_KEY}', found {sorted(extra)}"
                )
            name = values[SECRET_REF_KEY]
            if not isinstance(name, str) or not SECRET_NAME.fullmatch(name):
                errors.append(
                    f"{path}.{SECRET_REF_KEY} must match "
                    f"{SECRET_NAME.pattern}: {name!r}"
                )
            else:
                found.append((path, name))
            return found
        for key, item in values.items():
            found.extend(_walk_secret_refs(item, f"{path}.{key}", errors))
    elif isinstance(values, list):
        for index, item in enumerate(values):
            found.extend(_walk_secret_refs(item, f"{path}[{index}]", errors))
    return found


def validate_values(
    schema: Mapping[str, Any], values: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """校验配置值；返回 (原值, 错误列表)。空 schema 视为 {} 自由对象。"""
    errors: list[str] = []
    if not isinstance(values, Mapping):
        return {}, ["config values must be a JSON object"]

    validator_schema = dict(schema) if schema else {
        "type": "object", "additionalProperties": True,
    }
    if validator_schema.get("type") == "object" and "additionalProperties" not in validator_schema:
        # manifest 校验层已强制声明；此处兜底避免静默放行。
        validator_schema["additionalProperties"] = True
    try:
        validator = Draft202012Validator(validator_schema)
    except Exception as error:  # schema 本身非法
        return dict(values), [f"invalid config schema: {error}"]

    for error in sorted(validator.iter_errors(dict(values)),
                        key=lambda item: list(item.absolute_path)):
        path = ".".join(str(part) for part in error.absolute_path) or "<root>"
        errors.append(f"{path}: {error.message}")

    _walk_secret_refs(dict(values), "config", errors)
    return dict(values), errors


def resolve_values(
    values: Mapping[str, Any], *,
    resolver: Callable[[str, str], str] | None = None,
) -> dict[str, Any]:
    """把 ``{"$secret": NAME}`` 展开为真实值；仅在运行时调用点使用。

    ``resolver(name, default)`` 默认是 ``services.api.secrets.secret``。
    """
    if resolver is None:
        from services.api.secrets import secret as default_resolver

        resolver = lambda name, default="": default_resolver(name, default)  # noqa: E731

    def expand(item: Any) -> Any:
        if isinstance(item, Mapping):
            if set(item) == {SECRET_REF_KEY} and isinstance(item[SECRET_REF_KEY], str):
                return resolver(item[SECRET_REF_KEY], "")
            return {key: expand(value) for key, value in item.items()}
        if isinstance(item, list):
            return [expand(value) for value in item]
        return item

    return {key: expand(value) for key, value in dict(values).items()}


def missing_secrets(
    values: Mapping[str, Any], *,
    resolver: Callable[[str, str], str] | None = None,
) -> list[str]:
    """引用了但当前环境取不到值的 secret 名称（按引用顺序去重）。"""
    if resolver is None:
        from services.api.secrets import secret as default_resolver

        resolver = lambda name, default="": default_resolver(name, default)  # noqa: E731
    refs = _walk_secret_refs(dict(values), "config", [])
    missing: list[str] = []
    for _, name in refs:
        if not resolver(name, "") and name not in missing:
            missing.append(name)
    return missing


def redact(values: Mapping[str, Any]) -> dict[str, Any]:
    """回显形态：secret 引用降级为 ``{"$secret": NAME, "$set": bool}``。

    无论环境里有没有真实值，API 响应都只走这个函数——不提供任何
    「读回明文」的路径。
    """
    from services.api.secrets import secret as default_resolver

    def mask(item: Any) -> Any:
        if isinstance(item, Mapping):
            if set(item) == {SECRET_REF_KEY} and isinstance(item[SECRET_REF_KEY], str):
                name = item[SECRET_REF_KEY]
                return {
                    SECRET_REF_KEY: name,
                    "$set": bool(default_resolver(name, "")),
                }
            return {key: mask(value) for key, value in item.items()}
        if isinstance(item, list):
            return [mask(value) for value in item]
        return item

    return {key: mask(value) for key, value in dict(values).items()}


def activate_config(
    db, *, tenant_id: str, plugin_id: str,
    values: Mapping[str, Any], schema: Mapping[str, Any],
    created_by: str | None = None,
) -> int:
    """校验并写入新配置版本，立即激活；返回 config_version。"""
    _, errors = validate_values(schema, values)
    if errors:
        raise ConfigError(errors)
    row = db.execute(
        "SELECT COALESCE(MAX(config_version), 0) AS latest "
        "FROM plugin_config_versions WHERE tenant_id=? AND plugin_id=?",
        (tenant_id, plugin_id),
    ).fetchone()
    config_version = int(row["latest"]) + 1
    config_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO plugin_config_versions"
        "(id,tenant_id,plugin_id,config_version,schema_json,values_json,created_by,activated_at) "
        "VALUES(?,?,?,?,?,?,?,now())",
        (
            config_id, tenant_id, plugin_id, config_version,
            json.dumps(dict(schema), ensure_ascii=False),
            json.dumps(dict(values), ensure_ascii=False),
            created_by,
        ),
    )
    db.execute(
        "UPDATE plugins SET active_config_version_id=?, config=?, updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (config_id, json.dumps(dict(values), ensure_ascii=False),
         plugin_id, tenant_id),
    )
    db.commit()
    return config_version


def active_config(db, tenant_id: str, plugin_id: str) -> tuple[int, dict] | None:
    row = db.execute(
        "SELECT cv.config_version, cv.values_json "
        "FROM plugins p JOIN plugin_config_versions cv "
        "  ON cv.id = p.active_config_version_id "
        "WHERE p.id=? AND p.tenant_id=?",
        (plugin_id, tenant_id),
    ).fetchone()
    if not row:
        return None
    values = row["values_json"]
    if isinstance(values, str):
        values = json.loads(values)
    return int(row["config_version"]), dict(values)


def list_versions(db, tenant_id: str, plugin_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT config_version, values_json, created_by, created_at, activated_at "
        "FROM plugin_config_versions "
        "WHERE tenant_id=? AND plugin_id=? ORDER BY config_version DESC",
        (tenant_id, plugin_id),
    ).fetchall()
    result = []
    for row in rows:
        values = row["values_json"]
        if isinstance(values, str):
            values = json.loads(values)
        result.append({
            "config_version": int(row["config_version"]),
            "values": redact(values),
            "created_by": str(row["created_by"]) if row["created_by"] else None,
            "created_at": row["created_at"],
            "activated_at": row["activated_at"],
        })
    return result


def activate_version(
    db, *, tenant_id: str, plugin_id: str, config_version: int,
) -> int:
    """回滚/切换到历史版本；该版本的值原样成为激活配置。"""
    row = db.execute(
        "SELECT id, values_json FROM plugin_config_versions "
        "WHERE tenant_id=? AND plugin_id=? AND config_version=?",
        (tenant_id, plugin_id, config_version),
    ).fetchone()
    if not row:
        raise ConfigError([f"config version {config_version} not found"])
    values = row["values_json"]
    if isinstance(values, str):
        values = json.loads(values)
    db.execute(
        "UPDATE plugin_config_versions SET activated_at=now() WHERE id=?",
        (row["id"],),
    )
    db.execute(
        "UPDATE plugins SET active_config_version_id=?, config=?, updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (row["id"], json.dumps(dict(values), ensure_ascii=False),
         plugin_id, tenant_id),
    )
    db.commit()
    return config_version
