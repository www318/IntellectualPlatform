"""本地 ``SKILL.md`` 技能包解析与导入。

只接受用户选择的目录内容（路径 + 文本），不接收任意本机绝对路径，也不执行
脚本或安装依赖。路径穿越、重复文件、文件数量与总大小都在这里统一校验。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

MAX_FILES = 200
MAX_FILE_BYTES = 200_000
MAX_TOTAL_BYTES = 1_000_000
MAX_BODY_CHARS = 20_000
CONTEXT_BUDGET = 6000
NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,119}$")
KNOWN_FIELDS = {"name", "display_name", "description", "version"}
# skill-manifest.v1 声明字段：导入时落 skill_definitions.manifest_json，
# 只作声明与审计依据——运行时授权仍由 agent_skill_bindings 与 Guard 决定，
# 技能不能通过声明工具就自动获得权限。
MANIFEST_FIELDS = {"tools", "permissions", "inputs", "outputs", "risk_level", "entrypoint", "scope"}
_LIST_FIELDS = {"tools", "permissions", "inputs", "outputs"}
_INT_FIELDS = {"risk_level"}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_path(raw: str) -> tuple[str | None, str]:
    path = str(raw or "").strip()
    if not path:
        return None, "文件路径不能为空"
    if "\\" in path:
        return None, f"路径必须使用 / 分隔：{path}"
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return None, f"不接受绝对路径：{path}"
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return None, f"路径包含空段、. 或 ..：{path}"
    return path, ""


def _frontmatter(text: str) -> tuple[dict[str, str], dict[str, object], list[str], str]:
    """返回 (meta, manifest, unknown, body)。manifest 保存 skill-manifest.v1 声明字段。"""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, {}, [], text
    for index in range(1, len(lines)):
        if lines[index].strip() != "---":
            continue
        meta: dict[str, str] = {}
        manifest: dict[str, object] = {}
        unknown: list[str] = []
        for line in "".join(lines[1:index]).splitlines():
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if ":" not in line:
                unknown.append(line.strip())
                continue
            key, value = line.split(":", 1)
            key = key.strip()
            value = value.strip().strip("\"'")
            if key in KNOWN_FIELDS:
                meta[key] = value
            elif key in MANIFEST_FIELDS:
                if key in _LIST_FIELDS:
                    parts = [part.strip() for part in re.split(r"[,\s]+", value) if part.strip()]
                    manifest[key] = parts
                elif key in _INT_FIELDS:
                    try:
                        manifest[key] = max(0, min(3, int(value)))
                    except ValueError:
                        unknown.append(key)
                else:
                    manifest[key] = value
            else:
                unknown.append(key)
        return meta, manifest, unknown, "".join(lines[index + 1:]).lstrip("\n")
    return {}, {}, [], text


def preview(files: list[dict]) -> dict:
    """解析并校验一个技能包；不写数据库。"""
    errors: list[str] = []
    warnings: list[str] = []
    normalized: list[dict] = []
    seen: set[str] = set()
    total = 0

    if len(files) > MAX_FILES:
        errors.append(f"文件数量超过上限 {MAX_FILES}")
    for item in files:
        path, error = _normalize_path(item.get("path") or "")
        content = str(item.get("content") or "")
        if error:
            errors.append(error)
            continue
        assert path is not None
        if path in seen:
            errors.append(f"重复文件：{path}")
            continue
        seen.add(path)
        size = len(content.encode("utf-8"))
        if size > MAX_FILE_BYTES:
            errors.append(f"单个文件超过 {MAX_FILE_BYTES} 字节：{path}")
        total += size
        normalized.append({
            "path": path,
            "content": content,
            "bytes": size,
            "sha256": _digest(content),
        })
    if total > MAX_TOTAL_BYTES:
        errors.append(f"技能包总大小超过 {MAX_TOTAL_BYTES} 字节")

    # 文件选择器返回的是 ``<目录>/SKILL.md``：所有文件共享同一个顶层目录时去掉它，
    # 这样用户选择目录和选择文件两种方式得到同一份相对路径。
    if normalized and not any(item["path"] == "SKILL.md" for item in normalized):
        prefixes = {
            item["path"].split("/", 1)[0]
            for item in normalized
            if "/" in item["path"]
        }
        if len(prefixes) == 1 and all("/" in item["path"] for item in normalized):
            prefix = prefixes.pop() + "/"
            for item in normalized:
                item["path"] = item["path"][len(prefix):]

    skill_file = next((item for item in normalized if item["path"] == "SKILL.md"), None)
    if skill_file is None:
        errors.append("技能包根目录必须包含 SKILL.md")
    meta: dict[str, str] = {}
    manifest: dict[str, object] = {}
    body = ""
    unknown: list[str] = []
    if skill_file is not None:
        meta, manifest, unknown, body = _frontmatter(skill_file["content"])
        if not body.strip():
            errors.append("SKILL.md 正文不能为空")
        if len(body) > MAX_BODY_CHARS:
            errors.append(f"SKILL.md 正文超过 {MAX_BODY_CHARS} 字符")
        if unknown:
            warnings.append("以下字段暂不识别，已保留在预览中：" + "、".join(sorted(set(unknown))))

    name = (meta.get("name") or "").strip()
    if not name:
        errors.append("SKILL.md frontmatter 缺少 name")
    elif not NAME_PATTERN.match(name):
        errors.append("name 只能包含英文字母、数字、点、下划线与短横线，长度 2-120")
    try:
        version = int(meta.get("version") or 1)
        if version < 1:
            raise ValueError
    except ValueError:
        version = 1
        errors.append("version 必须是大于等于 1 的整数")

    package_digest = _digest(
        "\n".join(f"{item['path']}:{item['sha256']}" for item in sorted(normalized, key=lambda row: row["path"]))
    )
    body_truncated = len(body) > CONTEXT_BUDGET
    if body_truncated:
        warnings.append(
            f"正文 {len(body)} 字符，超过单技能上下文预算 {CONTEXT_BUDGET}，导入后运行时会截断"
        )
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "name": name,
        "display_name": (meta.get("display_name") or "").strip(),
        "description": (meta.get("description") or "").strip(),
        "version": version,
        "body": body,
        "content_chars": len(body),
        "truncated": body_truncated,
        "context_budget": CONTEXT_BUDGET,
        "files": [
            {"path": item["path"], "bytes": item["bytes"], "sha256": item["sha256"]}
            for item in normalized
        ],
        "total_bytes": total,
        "package_digest": package_digest,
        "unknown_fields": sorted(set(unknown)),
        "manifest": manifest,
    }


def create_skill(
    db,
    tenant_id: str,
    actor_id: str,
    parsed: dict,
    *,
    scope: str,
    status: str,
    enabled: bool,
    owner_user_id: str | None,
    agent_id: str | None,
    department_id: str | None,
    change_note: str = "",
) -> dict:
    """把已通过校验的技能包写成技能定义与首个不可变版本。"""
    skill_id = str(uuid.uuid4())
    description = parsed.get("description") or parsed.get("display_name") or ""
    note = (
        change_note
        or f"import package {parsed.get('package_digest', '')[:16]} with {len(parsed.get('files') or [])} files"
    )[:500]
    manifest_json = None
    if parsed.get("manifest"):
        manifest_json = json.dumps(parsed["manifest"], ensure_ascii=False, sort_keys=True)
    db.execute(
        "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,version,"
        "scope,owner_user_id,agent_id,department_id,status,source,manifest_json) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'imported',?)",
        (
            skill_id, tenant_id, parsed["name"], description, parsed["body"], enabled,
            int(parsed["version"]), scope, owner_user_id, agent_id, department_id, status,
            manifest_json,
        ),
    )
    db.execute(
        "INSERT INTO skill_versions(id,tenant_id,skill_id,version,name,description,content,enabled,"
        "scope,owner_user_id,agent_id,department_id,status,source,change_note,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'imported',?,?)",
        (
            str(uuid.uuid4()), tenant_id, skill_id, int(parsed["version"]), parsed["name"],
            description, parsed["body"], enabled, scope, owner_user_id, agent_id,
            department_id, status, note, actor_id,
        ),
    )
    return {
        "id": skill_id,
        "name": parsed["name"],
        "description": description,
        "version": int(parsed["version"]),
        "scope": scope,
        "status": status,
        "enabled": enabled,
        "source": "imported",
        "package_digest": parsed.get("package_digest"),
    }
