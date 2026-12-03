"""文档版本链与版本对比。

``documents`` 表按「同名文件每上传一次就多一行」保存版本：每行有自己的 ``id``
与自增的 ``version``，旧的 chunk 也留在 ``document_chunks`` 里（只按
``document_id + version`` 覆盖当次）。所以对比两版就是取两行的 chunk 做 diff，
不需要额外存储，也不会因为重新上传而丢掉历史。
"""
from __future__ import annotations

import uuid
from typing import Any

from services.api.document_diff import diff_chunks, render_summary

_VERSION_FIELDS = (
    "id,version,status,chunk_count,byte_size,checksum,index_error,media_type,created_at"
)
_CHUNK_FIELDS = "chunk_index,text,page_start,page_end,chunk_kind"


class VersionNotFound(LookupError):
    """文档或指定版本不存在（对调用方一律表现为 404）。"""


def _anchor(db, tenant_id: str, document_id: str) -> dict:
    row = db.execute(
        "SELECT id,filename,knowledge_base_id FROM documents WHERE id=? AND tenant_id=?",
        (document_id, tenant_id),
    ).fetchone()
    if row is None:
        raise VersionNotFound(f"document {document_id} not found")
    return dict(row)


def version_chain(db, tenant_id: str, document_id: str) -> tuple[dict, list[dict]]:
    """返回 (锚点文档, 同一文件名的全部版本)，按版本号升序。"""
    anchor = _anchor(db, tenant_id, document_id)
    rows = db.execute(
        f"SELECT {_VERSION_FIELDS} FROM documents "
        "WHERE tenant_id=? AND knowledge_base_id=? AND filename=? ORDER BY version",
        (tenant_id, anchor["knowledge_base_id"], anchor["filename"]),
    ).fetchall()
    return anchor, [dict(row) for row in rows]


def list_versions(db, tenant_id: str, document_id: str) -> dict[str, Any]:
    anchor, versions = version_chain(db, tenant_id, document_id)
    latest = max((int(item["version"]) for item in versions), default=None)
    return {
        "document_id": str(anchor["id"]),
        "knowledge_base_id": str(anchor["knowledge_base_id"]),
        "filename": anchor["filename"],
        "latest_version": latest,
        "versions": [
            {
                "document_id": str(item["id"]),
                "version": int(item["version"]),
                "status": item["status"],
                "chunk_count": int(item["chunk_count"] or 0),
                "byte_size": int(item["byte_size"] or 0),
                "checksum": item["checksum"],
                "index_error": item["index_error"],
                "media_type": item["media_type"],
                "created_at": item["created_at"],
                "is_current": int(item["version"]) == latest,
            }
            for item in versions
        ],
    }


def load_version_chunks(db, tenant_id: str, document_id: str) -> list[dict]:
    rows = db.execute(
        f"SELECT {_CHUNK_FIELDS} FROM document_chunks "
        "WHERE tenant_id=? AND document_id=? AND chunk_kind <> 'parent' ORDER BY chunk_index",
        (tenant_id, document_id),
    ).fetchall()
    return [dict(row) for row in rows]


def _pick(versions: list[dict], version: int, document_id: str) -> dict:
    for item in versions:
        if int(item["version"]) == int(version):
            if not int(item["chunk_count"] or 0):
                raise VersionNotFound(
                    f"version {version} of document {document_id} has no indexed content"
                )
            return item
    raise VersionNotFound(f"version {version} of document {document_id} not found")


def resolve_target(db, tenant_id: str, knowledge_base_id: str, *,
                   document_id: str = "", filename: str = "") -> dict:
    """定位要对比的文档版本链。

    Agent 不可能凭空知道 ``document_id``，所以允许用文件名，甚至完全不指定：
    知识库内如果只有一份文件存在多个版本，就默认用它。这样「这份文档有什么
    变化」在单文档场景下不需要任何参数。
    """
    document_id = str(document_id or "").strip()
    filename = str(filename or "").strip().strip("《》〈〉“”‘’\"'")
    if document_id:
        try:
            uuid.UUID(document_id)
        except (ValueError, AttributeError):
            # Planners sometimes put a human document title in the UUID field.
            # Treat that as a filename/title query instead of letting PostgreSQL
            # raise an invalid-input-syntax error while casting it to UUID.
            if filename:
                raise VersionNotFound("document_id must be a UUID; use filename for a document name")
            filename, document_id = document_id, ""

    if document_id:
        row = db.execute(
            "SELECT id,filename,knowledge_base_id FROM documents WHERE id=? AND tenant_id=?",
            (document_id, tenant_id),
        ).fetchone()
        if row is None or str(row["knowledge_base_id"]) != str(knowledge_base_id):
            raise VersionNotFound(f"document {document_id} not found in this knowledge base")
        return dict(row)

    if filename:
        # Exact names always win. Fuzzy filename matching must be unique; LIMIT 1
        # previously picked an arbitrary document when several names contained
        # the same short query.
        exact = db.execute(
            "SELECT id,filename,knowledge_base_id FROM documents "
            "WHERE tenant_id=? AND knowledge_base_id=? AND filename=? "
            "ORDER BY version DESC LIMIT 1",
            (tenant_id, knowledge_base_id, filename),
        ).fetchone()
        if exact is not None:
            return dict(exact)

        partial_names = db.execute(
            "SELECT DISTINCT filename FROM documents "
            "WHERE tenant_id=? AND knowledge_base_id=? AND filename ILIKE ? "
            "ORDER BY filename LIMIT 2",
            (tenant_id, knowledge_base_id, f"%{filename}%"),
        ).fetchall()
        if len(partial_names) > 1:
            raise VersionNotFound("document name matches multiple files; specify the exact filename")
        if partial_names:
            matched_name = str(partial_names[0]["filename"])
            row = db.execute(
                "SELECT id,filename,knowledge_base_id FROM documents "
                "WHERE tenant_id=? AND knowledge_base_id=? AND filename=? "
                "ORDER BY version DESC LIMIT 1",
                (tenant_id, knowledge_base_id, matched_name),
            ).fetchone()
            if row is not None:
                return dict(row)

        # A user's natural title may appear in the document body but not in the
        # uploaded filename (e.g. “采购制度” inside procurement-policy.txt).
        title_matches = db.execute(
            "SELECT DISTINCT d.filename FROM documents d "
            "WHERE d.tenant_id=? AND d.knowledge_base_id=? AND d.chunk_count>0 AND EXISTS ("
            "SELECT 1 FROM document_chunks c WHERE c.tenant_id=d.tenant_id "
            "AND c.knowledge_base_id=d.knowledge_base_id AND c.document_id=d.id "
            "AND c.chunk_kind<>'parent' AND c.chunk_index<=5 AND c.text ILIKE ?"
            ") ORDER BY d.filename LIMIT 2",
            (tenant_id, knowledge_base_id, f"%{filename}%"),
        ).fetchall()
        if len(title_matches) > 1:
            raise VersionNotFound("document title matches multiple files; specify the exact filename")
        if title_matches:
            matched_name = str(title_matches[0]["filename"])
            row = db.execute(
                "SELECT id,filename,knowledge_base_id FROM documents "
                "WHERE tenant_id=? AND knowledge_base_id=? AND filename=? "
                "ORDER BY version DESC LIMIT 1",
                (tenant_id, knowledge_base_id, matched_name),
            ).fetchone()
            if row is not None:
                return dict(row)
        raise VersionNotFound(f"no document named or titled {filename} in this knowledge base")

    rows = db.execute(
        "SELECT filename, COUNT(*) AS versions, MAX(created_at) AS latest "
        "FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND chunk_count > 0 "
        "GROUP BY filename HAVING COUNT(*) > 1 ORDER BY latest DESC LIMIT 2",
        (tenant_id, knowledge_base_id),
    ).fetchall()
    if not rows:
        raise VersionNotFound("this knowledge base has no document with multiple versions")
    if len(rows) > 1:
        raise VersionNotFound(
            "several documents have multiple versions; specify document_id or filename")
    row = db.execute(
        "SELECT id,filename,knowledge_base_id FROM documents "
        "WHERE tenant_id=? AND knowledge_base_id=? AND filename=? AND chunk_count > 0 "
        "ORDER BY version DESC LIMIT 1",
        (tenant_id, knowledge_base_id, rows[0]["filename"]),
    ).fetchone()
    if row is None:  # pragma: no cover - 上面已确认存在
        raise VersionNotFound("document not found")
    return dict(row)


def default_versions(versions: list[dict], from_version: int | None,
                     to_version: int | None) -> tuple[int, int]:
    """把缺省的版本号补成「最近一次变化」。"""
    indexed = sorted(int(item["version"]) for item in versions if int(item["chunk_count"] or 0))
    if len(indexed) < 2:
        raise VersionNotFound("this document has only one indexed version; nothing to compare")
    to_value = int(to_version) if to_version else indexed[-1]
    candidates = [value for value in indexed if value < to_value]
    if not candidates:
        raise VersionNotFound(f"version {to_value} has no earlier version to compare")
    from_value = int(from_version) if from_version else candidates[-1]
    return from_value, to_value


def compare_versions(db, tenant_id: str, document_id: str,
                     from_version: int | None = None,
                     to_version: int | None = None) -> dict[str, Any]:
    """比较同一文档的两个版本，返回可直接序列化的差异。

    版本号可以缺省：缺 ``to_version`` 用最新版本，缺 ``from_version`` 用它的
    前一版，即「最近一次改动」。
    """
    anchor, versions = version_chain(db, tenant_id, document_id)
    from_version, to_version = default_versions(versions, from_version, to_version)
    before = _pick(versions, from_version, document_id)
    after = _pick(versions, to_version, document_id)
    if from_version == to_version:
        raise ValueError("from_version and to_version must differ")

    result = diff_chunks(
        load_version_chunks(db, tenant_id, str(before["id"])),
        load_version_chunks(db, tenant_id, str(after["id"])),
    )
    result.update({
        "document_id": str(anchor["id"]),
        "knowledge_base_id": str(anchor["knowledge_base_id"]),
        "filename": anchor["filename"],
        "from": {"version": int(before["version"]), "document_id": str(before["id"]),
                 "created_at": before["created_at"], "checksum": before["checksum"]},
        "to": {"version": int(after["version"]), "document_id": str(after["id"]),
               "created_at": after["created_at"], "checksum": after["checksum"]},
    })
    result["answer"] = render_summary(
        result, filename=result["filename"],
        from_version=from_version, to_version=to_version,
    )
    return result


def tool_payload(db, tenant_id: str, document_id: str,
                 from_version: int | None = None,
                 to_version: int | None = None) -> dict[str, Any]:
    """Agent 工具载荷：一段可读摘要 + 可点击引用 + 结构化差异。"""
    result = compare_versions(db, tenant_id, document_id, from_version, to_version)
    citations: list[dict[str, Any]] = []
    for kind in ("added", "changed", "removed"):
        for entry in result["changes"][kind]:
            chunk_index = entry.get("chunk_index")
            if chunk_index is None:
                continue
            citations.append({
                "document_id": result["to"]["document_id"],
                "version": result["to"]["version"],
                "chunk_index": int(chunk_index),
                "page_start": entry.get("page_start"),
                "page_end": entry.get("page_end"),
                "filename": result["filename"],
                "text": (entry.get("after") or entry.get("text") or "")[:200],
            })
            if len(citations) >= 5:
                break
        if len(citations) >= 5:
            break
    result["citations"] = citations
    return result
