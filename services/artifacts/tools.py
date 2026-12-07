"""Agent 内置工具：交付物（artifact）查看与文本内容读取。

BRT-12 的证据闭环依赖：Browser QA 等角色需要按 run 找到
``browser-evidence/*`` 产物并读取 JSON 报告做验收断言。此前 artifact 只暴露给
HTTP API，Agent 工具面没有入口；本模块把既有 ``services.artifacts.store`` 的
权限模型（租户隔离 + 属主/管理员可见）原样接入工具调用，不新增数据平面。

图片类产物只返回元数据（Agent 循环没有视觉输入），文本类按上限截断返回，
避免整页证据挤占模型上下文。
"""
from __future__ import annotations

from services.artifacts import magic, store

TOOL_NAMES = ("artifact_list", "artifact_read")

_TEXT_MEDIA = {
    magic.JSON, magic.PLAIN, magic.MARKDOWN, magic.CSV, magic.HTML,
}

# 单次返回的正文字符上限；超出部分截断并标注。
MAX_CONTENT_CHARS = 24_000


def run_tool(tool_name: str, arguments: dict, *, db, tenant_id: str, user_id: str | None,
             can_read_all: bool = False) -> dict:
    if tool_name == "artifact_list":
        return _list(arguments, db=db, tenant_id=tenant_id, user_id=user_id,
                     can_read_all=can_read_all)
    if tool_name == "artifact_read":
        return _read(arguments, db=db, tenant_id=tenant_id, user_id=user_id,
                     can_read_all=can_read_all)
    raise ValueError(f"unknown artifact tool: {tool_name}")


def _list(arguments: dict, *, db, tenant_id: str, user_id: str | None,
          can_read_all: bool) -> dict:
    run_id = str(arguments.get("run_id") or "").strip()
    prefix = str(arguments.get("artifact_key_prefix") or "").strip()
    try:
        limit = min(max(int(arguments.get("limit") or 50), 1), 200)
    except (TypeError, ValueError):
        limit = 50
    # store 只支持精确 key；前缀过滤多取一些再截断。
    rows = store.list_artifacts(
        db, tenant_id, user_id, can_read_all=can_read_all,
        run_id=run_id, limit=limit if not prefix else min(limit * 4, 500),
    )
    if prefix:
        rows = [row for row in rows if str(row.get("artifact_key", "")).startswith(prefix)]
    return {
        "artifacts": [
            {
                "id": str(row["id"]),
                "name": row.get("name"),
                "artifact_key": row.get("artifact_key"),
                "media_type": row.get("media_type"),
                "size_bytes": row.get("size_bytes"),
                "run_id": str(row["run_id"]) if row.get("run_id") else None,
                "version": row.get("version"),
                "created_at": str(row.get("created_at") or ""),
            }
            for row in rows[:limit]
        ],
        "count": min(len(rows), limit),
    }


def _read(arguments: dict, *, db, tenant_id: str, user_id: str | None,
          can_read_all: bool) -> dict:
    artifact_id = str(arguments.get("artifact_id") or "").strip()
    if not artifact_id:
        raise ValueError("artifact_read 需要 artifact_id")
    row = store._load(db, tenant_id, artifact_id, user_id, can_read_all)
    media_type = magic.normalize_media_type(row["media_type"] or "")
    base = {
        "id": str(row["id"]),
        "name": row.get("name"),
        "artifact_key": row.get("artifact_key"),
        "media_type": media_type,
        "size_bytes": row.get("size_bytes"),
        "version": row.get("version"),
    }
    if media_type not in _TEXT_MEDIA:
        # 图片/二进制：只回元数据，正文由人通过下载链接查看。
        base["content"] = None
        base["note"] = "非文本产物不返回正文；图片证据请在交付物页面下载查看"
        return base
    from services.api import object_storage

    try:
        obj = object_storage.internal_client().get_object(
            Bucket=object_storage.bucket_name(), Key=row["object_key"],
        )
        payload = obj["Body"].read()
    except Exception as error:  # noqa: BLE001 - 对象存储错误原样转成工具失败
        raise store.ArtifactStorageError(f"object storage is unavailable: {error}") from error
    text = payload.decode("utf-8", errors="replace")
    truncated = len(text) > MAX_CONTENT_CHARS
    base["content"] = text[:MAX_CONTENT_CHARS]
    base["truncated"] = truncated
    return base
