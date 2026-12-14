"""Knowledge base, document upload and retrieval routes."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from typing import Any

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from services.api import document_versions, object_storage
from services.api.database import get_db
from services.api.document_acl import document_acl_entries, replace_document_acl, visible_document_ids
from services.api.ingestion import extract_payload
from services.api.routers.common import audit, dispatch_ingestion, knowledge_answer, owned_kb
from services.api.routers.models import DocumentAclRequest, DocumentMetadataRequest, DocumentRelationRequest, IngestUrlRequest, KnowledgeBaseRequest, PresignUploadRequest, QueryRequest
from services.api.security import current_user
from services.model_gateway.client import profile_client
from services.web_search.fetch import FetchError, fetch_document
from services.web_search.security import UnsafeURLError
from packages.connector_hub.models import AclEntry

router = APIRouter()


# --- response models -------------------------------------------------------
# Handlers here return plain dicts/lists, which FastAPI documents as an empty
# schema. Declaring the shape publishes it in the OpenAPI snapshot and the
# generated TypeScript client. extra="allow" + response_model_exclude_unset
# keeps the wire format unchanged (keys appear only when the handler produced
# them); timestamps stay Any because rows carry datetimes or ISO strings.


class KnowledgeBase(BaseModel):
    """A knowledge base row; POST returns owned_kb()'s narrower subset."""

    model_config = ConfigDict(extra="allow")

    id: str
    name: str
    description: str
    tenant_id: str | None = None
    created_by: str | None = None
    deleted_at: Any = None
    created_at: Any = None
    document_count: int | None = None


class DocumentRecord(BaseModel):
    """A document row returned by the list/detail queries."""

    model_config = ConfigDict(extra="allow")

    id: str
    filename: str
    media_type: str
    byte_size: int
    version: int
    status: str
    checksum: str
    chunk_count: int
    index_error: str
    # documents.metadata is JSONB; the DB layer hands JSON back as text.
    metadata: Any
    created_at: Any = None


class PresignUploadResponse(BaseModel):
    """Presigned PUT target returned by /uploads/presign."""

    model_config = ConfigDict(extra="allow")

    document_id: str
    upload_url: str
    method: str
    expires_in: int
    headers: dict[str, str]


class DocumentVersion(BaseModel):
    """One entry in a document's version chain."""

    model_config = ConfigDict(extra="allow")

    document_id: str
    version: int
    status: str
    chunk_count: int
    byte_size: int
    checksum: str | None = None
    index_error: str | None = None
    media_type: str | None = None
    created_at: Any = None
    is_current: bool


class DocumentVersionList(BaseModel):
    """The full version chain for one document filename."""

    model_config = ConfigDict(extra="allow")

    document_id: str
    knowledge_base_id: str
    filename: str
    latest_version: int | None = None
    versions: list[DocumentVersion]


class DiffCounts(BaseModel):
    model_config = ConfigDict(extra="allow")

    added: int
    removed: int
    changed: int
    unchanged: int


class DiffChange(BaseModel):
    """A changed chunk; added/removed carry ``text``, changed carries before/after."""

    model_config = ConfigDict(extra="allow")

    kind: str
    chunk_index: int | None = None
    page_start: int | None = None
    page_end: int | None = None
    text: str | None = None
    before: str | None = None
    after: str | None = None


class DiffChanges(BaseModel):
    model_config = ConfigDict(extra="allow")

    added: list[DiffChange]
    removed: list[DiffChange]
    changed: list[DiffChange]


class DiffSections(BaseModel):
    model_config = ConfigDict(extra="allow")

    before: int
    after: int
    ignored_before: int
    ignored_after: int


class VersionRef(BaseModel):
    """One side of a version diff."""

    model_config = ConfigDict(extra="allow")

    version: int
    document_id: str
    created_at: Any = None
    checksum: str | None = None


class DocumentVersionDiff(BaseModel):
    """Structured chunk diff between two versions (``from`` is an alias)."""

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    document_id: str
    knowledge_base_id: str
    filename: str
    counts: DiffCounts
    similarity: float
    changes: DiffChanges
    ignored_noise: list[str]
    truncated: bool
    sections: DiffSections
    from_: VersionRef = Field(alias="from")
    to: VersionRef
    answer: str


class DocumentDownloadUrl(BaseModel):
    model_config = ConfigDict(extra="allow")

    download_url: str
    expires_in: int


class DocumentSourceLink(BaseModel):
    model_config = ConfigDict(extra="allow")

    source_url: str
    page: int | None = None
    chunk_index: int
    expires_in: int


class DocumentUploadResult(BaseModel):
    """Result of a direct multipart upload."""

    model_config = ConfigDict(extra="allow")

    id: str
    filename: str
    byte_size: int
    version: int
    checksum: str
    status: str


class DocumentAclEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    subject_type: str
    subject_id: str
    permission: str


class Citation(BaseModel):
    """A retrieval hit promoted to a citation (shape varies by retrieval path)."""

    model_config = ConfigDict(extra="allow")

    citation_index: int
    id: str | None = None
    tenant_id: str | None = None
    document_id: str | None = None
    filename: str | None = None
    version: int | None = None
    chunk_index: int | None = None
    chunk_kind: str | None = None
    parent_chunk_index: int | None = None
    text: str | None = None
    start_offset: int | None = None
    end_offset: int | None = None
    page_start: int | None = None
    page_end: int | None = None
    token_count: int | None = None
    score: float | None = None
    score_breakdown: dict[str, Any] | None = None
    retrieval: dict[str, Any] | None = None
    parent_text: str | None = None
    graph_context: str | None = None
    evidence_id: str | None = None
    graph_evidence: list[dict[str, Any]] | None = None


class KnowledgeQueryResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    question: str
    answer: str
    citations: list[Citation]
    mode: str


class DocumentMetadataResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    # JSONB is returned as the raw JSON string by the database layer.
    metadata: Any


class DocumentRelation(BaseModel):
    """A document-level relation with the peer document summary."""

    model_config = ConfigDict(extra="allow")

    id: str
    relation_type: str
    context: str
    weight: float
    created_at: Any = None
    document_id: str
    filename: str
    version: int
    status: str


class GraphNode(BaseModel):
    """Document or entity node; document nodes add version/status/central."""

    model_config = ConfigDict(extra="allow")

    id: str
    kind: str
    label: str
    version: int | None = None
    status: str | None = None
    central: bool | None = None
    type: str | None = None


class GraphEdge(BaseModel):
    model_config = ConfigDict(extra="allow")

    source: str
    target: str
    relation: str
    kind: str


class DocumentGraph(BaseModel):
    model_config = ConfigDict(extra="allow")

    nodes: list[GraphNode]
    edges: list[GraphEdge]


class IngestUrlResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    filename: str
    version: int
    status: str
    title: str


class RestoredDocumentResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    filename: str
    version: int
    restored_from: int
    status: str


def _can_manage_documents(db, auth) -> bool:
    return db.execute(
        "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id AND r.tenant_id=ur.tenant_id "
        "WHERE ur.tenant_id=? AND ur.user_id=? AND r.name='admin' LIMIT 1",
        (auth["tenant"], auth["sub"]),
    ).fetchone() is not None


def _require_document_read(db, auth, doc_id: str) -> None:
    if _can_manage_documents(db, auth):
        return
    if doc_id not in visible_document_ids(db, auth["tenant"], auth["sub"], [doc_id]):
        # 安全审计：受限文档的读取尝试（对外仍是 404，不暴露存在性）。
        from services.api.audit_log import record_security_event

        record_security_event(
            db,
            tenant_id=auth.get("tenant"),
            event="document_read_denied",
            outcome="denied",
            actor=auth.get("sub"),
            detail={"document_id": str(doc_id)},
        )
        raise HTTPException(404, "Document not found")


@router.get("/api/knowledge-bases", response_model=list[KnowledgeBase], response_model_exclude_unset=True)
def list_knowledge_bases(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT k.*, COUNT(d.id) AS document_count FROM knowledge_bases k "
        "LEFT JOIN documents d ON d.knowledge_base_id=k.id AND d.tenant_id=k.tenant_id "
        "WHERE k.tenant_id=? GROUP BY k.id ORDER BY k.created_at DESC", (auth["tenant"],)
    ).fetchall()
    result = [dict(row) for row in rows]
    if _can_manage_documents(db, auth) or not result:
        return result
    documents = db.execute("SELECT id,knowledge_base_id FROM documents WHERE tenant_id=?", (auth["tenant"],)).fetchall()
    visible = visible_document_ids(db, auth["tenant"], auth["sub"], [str(row["id"]) for row in documents])
    counts: dict[str, int] = {}
    for document in documents:
        if str(document["id"]) in visible:
            key = str(document["knowledge_base_id"])
            counts[key] = counts.get(key, 0) + 1
    for kb in result:
        kb["document_count"] = counts.get(str(kb["id"]), 0)
    return result


@router.post("/api/knowledge-bases", status_code=201, response_model=KnowledgeBase, response_model_exclude_unset=True)
def create_knowledge_base(body: KnowledgeBaseRequest, auth=Depends(current_user), db=Depends(get_db)):
    kb_id = str(uuid.uuid4())
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,description,created_by) VALUES(?,?,?,?,?)", (kb_id, auth["tenant"], body.name, body.description, auth["sub"]))
    audit(db, auth, "create", "knowledge_base", kb_id, {"name": body.name})
    db.commit()
    return owned_kb(db, auth["tenant"], kb_id)


@router.delete("/api/knowledge-bases/{kb_id}", status_code=204)
def delete_knowledge_base(kb_id: str, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    object_rows = db.execute("SELECT object_key FROM documents WHERE knowledge_base_id=? AND tenant_id=?", (kb_id, auth["tenant"])).fetchall()
    try:
        for object_row in object_rows:
            object_storage.delete_object(object_row["object_key"])
    except Exception as error:
        raise HTTPException(503, "Could not remove all knowledge base objects") from error
    db.execute("DELETE FROM documents WHERE knowledge_base_id=? AND tenant_id=?", (kb_id, auth["tenant"]))
    db.execute("DELETE FROM knowledge_bases WHERE id=? AND tenant_id=?", (kb_id, auth["tenant"]))
    audit(db, auth, "delete", "knowledge_base", kb_id)
    db.commit()


@router.get("/api/knowledge-bases/{kb_id}/documents", response_model=list[DocumentRecord], response_model_exclude_unset=True)
def list_documents(kb_id: str, filter: str | None = None, auth=Depends(current_user), db=Depends(get_db)):
    """知识库文档列表；``filter`` 为 JSON 对象，按文档 metadata 做包含匹配。

    例如 ``?filter={"category":"os","tags":["linux"]}`` 命中 category 为 os 且
    tags 数组包含 linux 的文档（依赖 ``documents.metadata`` 的 GIN 索引）。
    """
    owned_kb(db, auth["tenant"], kb_id)
    sql = ("SELECT id,filename,media_type,byte_size,version,status,checksum,chunk_count,index_error,metadata,created_at FROM documents "
           "WHERE knowledge_base_id=? AND tenant_id=?")
    params: list = [kb_id, auth["tenant"]]
    if filter:
        try:
            criteria = json.loads(filter)
        except (TypeError, ValueError) as error:
            raise HTTPException(400, "filter must be a JSON object") from error
        if not isinstance(criteria, dict):
            raise HTTPException(400, "filter must be a JSON object")
        sql += " AND metadata @> ?"
        params.append(criteria)
    sql += " ORDER BY created_at DESC"
    rows = db.execute(sql, params).fetchall()
    if _can_manage_documents(db, auth):
        return [dict(row) for row in rows]
    visible = visible_document_ids(db, auth["tenant"], auth["sub"], [str(row["id"]) for row in rows])
    return [dict(row) for row in rows if str(row["id"]) in visible]


@router.post("/api/knowledge-bases/{kb_id}/uploads/presign", status_code=201, response_model=PresignUploadResponse, response_model_exclude_unset=True)
def presign_document_upload(kb_id: str, body: PresignUploadRequest, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    max_bytes = int(os.getenv("IPX_MAX_UPLOAD_MB", "20")) * 1024 * 1024
    if body.byte_size > max_bytes:
        raise HTTPException(413, f"File exceeds the {max_bytes // (1024 * 1024)} MB limit")
    filename = body.filename.replace("\\", "/").split("/")[-1].strip()
    if not filename or filename in {".", ".."}:
        raise HTTPException(400, "Invalid filename")
    if filename.rsplit(".", 1)[-1].lower() not in {"pdf", "txt", "md"}:
        raise HTTPException(415, "Supported file types are PDF, TXT, and Markdown")
    existing = db.execute(
        "SELECT MAX(version) FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND filename=?",
        (auth["tenant"], kb_id, filename),
    ).fetchone()[0]
    version, doc_id = (existing or 0) + 1, str(uuid.uuid4())
    key = f"{auth['tenant']}/{kb_id}/{doc_id}/v{version}/{filename}"
    try:
        object_storage.ensure_bucket()
        upload_url = object_storage.presign_put(key, body.media_type, body.sha256.lower())
    except Exception as error:
        raise HTTPException(503, "Object storage is unavailable") from error
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES(?,?,?,?,?,'',?,?,'upload_pending',?,?,?)",
        (doc_id, auth["tenant"], kb_id, filename, body.media_type, body.byte_size, version, body.sha256.lower(), key, auth["sub"]),
    )
    audit(db, auth, "upload.presign", "document", doc_id, {"filename": filename, "version": version, "object_key": key})
    db.commit()
    return {"document_id": doc_id, "upload_url": upload_url, "method": "PUT", "expires_in": 900,
            "headers": {"Content-Type": body.media_type, "x-amz-meta-sha256": body.sha256.lower()}}


@router.post("/api/documents/{doc_id}/complete")
def complete_document_upload(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    if row["status"] in {"indexed", "queued", "indexing"}:
        return {"id": doc_id, "status": row["status"], "byte_size": row["byte_size"], "checksum": row["checksum"]}
    if row["status"] != "upload_pending" or not row["object_key"]:
        raise HTTPException(409, "Document is not awaiting upload")
    try:
        stored = object_storage.head_object(row["object_key"])
        if stored["ContentLength"] != row["byte_size"]:
            raise HTTPException(422, "Uploaded file size does not match the upload request")
        if stored.get("Metadata", {}).get("sha256", "").lower() != row["checksum"].lower():
            raise HTTPException(422, "Uploaded file checksum metadata does not match")
        payload = object_storage.read_object(row["object_key"])
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(503, "Could not verify uploaded object") from error
    content, byte_size = extract_payload(row["filename"], row["media_type"], payload, int(os.getenv("IPX_MAX_UPLOAD_MB", "20")) * 1024 * 1024)
    actual_checksum = hashlib.sha256(payload).hexdigest()
    if actual_checksum != row["checksum"].lower():
        raise HTTPException(422, "Uploaded file checksum does not match")
    db.execute("UPDATE documents SET content=?,byte_size=? WHERE id=? AND tenant_id=?", (content, byte_size, doc_id, auth["tenant"]))
    db.commit()
    updated = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    status = dispatch_ingestion(db, auth["tenant"], updated)
    audit(db, auth, "upload.complete", "document", doc_id, {"byte_size": byte_size, "checksum": actual_checksum, "status": status})
    payload_body = {"id": doc_id, "filename": row["filename"], "byte_size": byte_size, "version": row["version"], "checksum": actual_checksum, "status": status}
    return JSONResponse(status_code=202 if status == "queued" else 200, content=payload_body)


@router.get("/api/documents/{doc_id}/content")
def document_content(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Raw object bytes for trusted callers; the Feishu worker re-uploads it."""
    row = db.execute(
        "SELECT filename,media_type,object_key,status FROM documents WHERE id=? AND tenant_id=?",
        (doc_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    _require_document_read(db, auth, doc_id)
    if not row["object_key"] or row["status"] != "indexed":
        raise HTTPException(409, "Document object is not available")
    try:
        payload = object_storage.read_object(row["object_key"])
    except Exception as error:
        raise HTTPException(503, "Object storage is unavailable") from error
    return Response(
        content=payload,
        media_type=row["media_type"] or "application/octet-stream",
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(row['filename'])}"},
    )


@router.get("/api/documents/{doc_id}/versions", response_model=DocumentVersionList, response_model_exclude_unset=True)
def list_document_versions(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """同一份文件的全部历史版本；同名文件重新上传即产生新版本。"""
    _require_document_read(db, auth, doc_id)
    try:
        return document_versions.list_versions(db, auth["tenant"], doc_id)
    except document_versions.VersionNotFound as error:
        raise HTTPException(404, str(error)) from error


@router.get("/api/documents/{doc_id}/versions/{from_version}/diff/{to_version}", response_model=DocumentVersionDiff, response_model_exclude_unset=True)
def diff_document_versions(doc_id: str, from_version: int, to_version: int,
                           auth=Depends(current_user), db=Depends(get_db)):
    """比较两个版本的正文：新增/删除/修改，带页码与片段索引。"""
    _require_document_read(db, auth, doc_id)
    try:
        return document_versions.compare_versions(
            db, auth["tenant"], doc_id, from_version, to_version)
    except document_versions.VersionNotFound as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(400, str(error)) from error


@router.get("/api/documents/{doc_id}/download-url", response_model=DocumentDownloadUrl, response_model_exclude_unset=True)
def document_download_url(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT filename,object_key,status FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    _require_document_read(db, auth, doc_id)
    if not row["object_key"] or row["status"] != "indexed":
        raise HTTPException(409, "Document object is not available")
    try:
        return {"download_url": object_storage.presign_get(row["object_key"], row["filename"]), "expires_in": 900}
    except Exception as error:
        raise HTTPException(503, "Object storage is unavailable") from error


@router.get("/api/documents/{doc_id}/source-link", response_model=DocumentSourceLink, response_model_exclude_unset=True)
def document_source_link(doc_id: str, chunk_index: int, version: int, auth=Depends(current_user), db=Depends(get_db)):
    """Resolve a cited chunk against the current document and current ACL at click time."""
    row = db.execute(
        "SELECT filename,object_key,media_type,status,version FROM documents WHERE id=? AND tenant_id=?",
        (doc_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    _require_document_read(db, auth, doc_id)
    if row["status"] != "indexed" or int(row["version"]) != version or not row["object_key"]:
        raise HTTPException(409, "Citation no longer points to the current document version")
    chunk = db.execute(
        "SELECT chunk_index,page_start,page_end FROM document_chunks "
        "WHERE tenant_id=? AND document_id=? AND version=? AND chunk_index=?",
        (auth["tenant"], doc_id, version, chunk_index),
    ).fetchone()
    if not chunk:
        raise HTTPException(404, "Citation chunk not found")
    try:
        url = object_storage.presign_get(row["object_key"], row["filename"], inline=True)
    except Exception as error:
        raise HTTPException(503, "Object storage is unavailable") from error
    page = int(chunk["page_start"]) if chunk["page_start"] else None
    if page and (row["media_type"] == "application/pdf" or str(row["filename"]).lower().endswith(".pdf")):
        url += f"#page={page}"
    return {"source_url": url, "page": page, "chunk_index": chunk_index, "expires_in": 900}


@router.get("/api/documents/{doc_id}", response_model=DocumentRecord, response_model_exclude_unset=True)
def get_document(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT id,filename,media_type,byte_size,version,status,checksum,chunk_count,index_error,metadata,created_at "
        "FROM documents WHERE id=? AND tenant_id=?",
        (doc_id, auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    _require_document_read(db, auth, doc_id)
    return dict(row)


@router.post("/api/documents/{doc_id}/reindex")
def reindex_document(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    _require_document_read(db, auth, doc_id)
    if not row["content"] and not row["object_key"]:
        raise HTTPException(409, "Document has no stored content to index")
    status = dispatch_ingestion(db, auth["tenant"], row)
    audit(db, auth, "document.reindex", "document", doc_id, {"status": status})
    return JSONResponse(status_code=202 if status == "queued" else 200, content={"id": doc_id, "status": status})


@router.post("/api/knowledge-bases/{kb_id}/documents", status_code=201, response_model=DocumentUploadResult, response_model_exclude_unset=True)
async def upload_document(kb_id: str, file: UploadFile = File(...), auth=Depends(current_user), db=Depends(get_db)):
    max_bytes = int(os.getenv("IPX_MAX_UPLOAD_MB", "20")) * 1024 * 1024
    # 先按上限 +1 读：超限文件不会整份进内存，解析仍在工作线程里做。
    head = await file.read(max_bytes + 1)

    def _store() -> dict:
        """解析、入库与对象存储的同步段（pypdf 解析、S3、索引派发都在这里）。"""
        owned_kb(db, auth["tenant"], kb_id)
        filename = (file.filename or "document").replace("\\", "/").split("/")[-1][:255]
        content, byte_size = extract_payload(
            file.filename or "document", file.content_type or "application/octet-stream", head, max_bytes,
        )
        doc_id = str(uuid.uuid4())
        existing = db.execute(
            "SELECT MAX(version) FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND filename=?",
            (auth["tenant"], kb_id, filename),
        ).fetchone()[0]
        version = (existing or 0) + 1
        file.file.seek(0)
        payload = file.file.read()
        checksum = hashlib.sha256(payload).hexdigest()
        key = f"{auth['tenant']}/{kb_id}/{doc_id}/v{version}/{filename}"
        try:
            object_storage.ensure_bucket()
            object_storage.internal_client().put_object(Bucket=object_storage.bucket_name(), Key=key, Body=payload, ContentType=file.content_type or "application/octet-stream")
        except Exception as error:
            raise HTTPException(503, "Object storage is unavailable") from error
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) VALUES(?,?,?,?,?,?,?,?,'queued',?,?,?)",
            (doc_id, auth["tenant"], kb_id, filename, file.content_type or "application/octet-stream", content, byte_size, version, checksum, key, auth["sub"]),
        )
        db.commit()
        inserted = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
        status = dispatch_ingestion(db, auth["tenant"], inserted)
        audit(db, auth, "upload", "document", doc_id, {"filename": filename, "version": version, "checksum": checksum, "status": status})
        return {"id": doc_id, "filename": filename, "byte_size": byte_size, "version": version, "checksum": checksum, "status": status}

    return await run_in_threadpool(_store)


@router.delete("/api/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT object_key FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    _require_document_read(db, auth, doc_id)
    try:
        object_storage.delete_object(row["object_key"])
    except Exception as error:
        raise HTTPException(503, "Could not remove document object") from error
    # 关系证据随 documents 级联删除；删除前先记录受影响的关系，删除后重算状态。
    relation_ids = [
        str(row["relation_id"]) for row in db.execute(
            "SELECT DISTINCT relation_id FROM entity_relation_evidence "
            "WHERE tenant_id=? AND document_id=?",
            (auth["tenant"], doc_id),
        ).fetchall()
    ]
    result = db.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"]))
    if result.rowcount == 0:
        raise HTTPException(404, "Document not found")
    from services.api.context_facts import propagate_document_deletion

    cleanup = propagate_document_deletion(
        db, auth["tenant"], doc_id, relation_ids=relation_ids,
    )
    index_cleanup_failed = False
    try:
        from services.api.vector_store import get_vector_store
        get_vector_store().delete_document(auth["tenant"], doc_id)
    except Exception:
        index_cleanup_failed = True
    try:
        from services.api.lexical_store import get_lexical_store
        get_lexical_store().delete_document(auth["tenant"], doc_id)
    except Exception:
        index_cleanup_failed = True
    audit(db, auth, "delete", "document", doc_id,
          {**cleanup, "index_cleanup_failed": index_cleanup_failed})
    db.commit()


@router.get("/api/documents/{doc_id}/acl", response_model=list[DocumentAclEntry], response_model_exclude_unset=True)
def get_document_acl(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    from services.api.routers.common import require_admin

    require_admin(db, auth)
    row = db.execute("SELECT id FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    return [entry.to_dict() for entry in document_acl_entries(db, auth["tenant"], doc_id)]


@router.put("/api/documents/{doc_id}/acl", response_model=list[DocumentAclEntry], response_model_exclude_unset=True)
def set_document_acl(doc_id: str, body: DocumentAclRequest, auth=Depends(current_user), db=Depends(get_db)):
    from services.api.routers.common import require_admin

    require_admin(db, auth)
    row = db.execute("SELECT id FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    try:
        entries = [AclEntry.from_dict(item) for item in body.entries]
    except (TypeError, ValueError) as error:
        raise HTTPException(422, str(error)) from error
    replace_document_acl(db, auth["tenant"], doc_id, entries)
    audit(db, auth, "document.acl.update", "document", doc_id, {"entries": len(entries)})
    db.commit()
    return [entry.to_dict() for entry in entries]


@router.post("/api/knowledge-bases/{kb_id}/query", response_model=KnowledgeQueryResult, response_model_exclude_unset=True)
def query_knowledge_base(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    # 指定了 Model Profile 就用它回答，未指定时走平台默认模型。
    client = profile_client(db, auth["tenant"], body.model_profile_id) if body.model_profile_id else None
    result = knowledge_answer(db, auth["tenant"], kb_id, body.question, body.limit, auth["sub"], body.agent_id, client=client)
    return {"question": body.question, "answer": result["answer"], "citations": result["citations"], "mode": result["mode"]}


# ---------------------------------------------------------------------------
# 文档元数据（properties）与文档级关系（forward links / backlinks）。
# ---------------------------------------------------------------------------

def _relation_payload(row: dict) -> dict:
    """把一条 document_relations 行（已 JOIN 出对方文档摘要）转成响应。"""
    return {
        "id": row["id"],
        "relation_type": row["relation_type"],
        "context": row["context"],
        "weight": row["weight"],
        "created_at": row["created_at"],
        "document_id": row["document_id"],
        "filename": row["filename"],
        "version": row["version"],
        "status": row["status"],
    }


@router.patch("/api/documents/{doc_id}/metadata", response_model=DocumentMetadataResponse, response_model_exclude_unset=True)
def update_document_metadata(doc_id: str, body: DocumentMetadataRequest, auth=Depends(current_user), db=Depends(get_db)):
    """整体替换文档元数据（title/tags/category/source 等自由 JSON 对象）。"""
    _require_document_read(db, auth, doc_id)
    db.execute("UPDATE documents SET metadata=? WHERE id=? AND tenant_id=?", (body.metadata, doc_id, auth["tenant"]))
    audit(db, auth, "document.metadata.update", "document", doc_id, {"keys": sorted(body.metadata.keys())})
    db.commit()
    row = db.execute("SELECT id,metadata FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    return {"id": row["id"], "metadata": row["metadata"]}


@router.get("/api/documents/{doc_id}/relations", response_model=list[DocumentRelation], response_model_exclude_unset=True)
def list_document_relations(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """当前文档向外引用的关系（outgoing links）。"""
    _require_document_read(db, auth, doc_id)
    rows = db.execute(
        "SELECT r.id, r.relation_type, r.context, r.weight, r.created_at, "
        "d.id AS document_id, d.filename, d.version, d.status "
        "FROM document_relations r "
        "JOIN documents d ON d.id = r.target_document_id AND d.tenant_id = r.tenant_id "
        "WHERE r.tenant_id=? AND r.source_document_id=? "
        "ORDER BY r.created_at DESC",
        (auth["tenant"], doc_id),
    ).fetchall()
    return [_relation_payload(dict(row)) for row in rows]


@router.get("/api/documents/{doc_id}/backlinks", response_model=list[DocumentRelation], response_model_exclude_unset=True)
def list_document_backlinks(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """谁引用了当前文档（incoming links / backlinks）。"""
    _require_document_read(db, auth, doc_id)
    rows = db.execute(
        "SELECT r.id, r.relation_type, r.context, r.weight, r.created_at, "
        "d.id AS document_id, d.filename, d.version, d.status "
        "FROM document_relations r "
        "JOIN documents d ON d.id = r.source_document_id AND d.tenant_id = r.tenant_id "
        "WHERE r.tenant_id=? AND r.target_document_id=? "
        "ORDER BY r.created_at DESC",
        (auth["tenant"], doc_id),
    ).fetchall()
    return [_relation_payload(dict(row)) for row in rows]


@router.post("/api/documents/{doc_id}/relations", status_code=201, response_model=DocumentRelation, response_model_exclude_unset=True)
def create_document_relation(doc_id: str, body: DocumentRelationRequest, auth=Depends(current_user), db=Depends(get_db)):
    """建立「当前文档 → target_document_id」的关系；重复则更新 context/weight。"""
    _require_document_read(db, auth, doc_id)
    if body.target_document_id == doc_id:
        raise HTTPException(400, "A document cannot reference itself")
    target = db.execute(
        "SELECT id FROM documents WHERE id=? AND tenant_id=?",
        (body.target_document_id, auth["tenant"]),
    ).fetchone()
    if not target:
        raise HTTPException(404, "Target document not found")
    _require_document_read(db, auth, body.target_document_id)
    relation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO document_relations(id, tenant_id, source_document_id, target_document_id, relation_type, context, weight) "
        "VALUES(?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id, source_document_id, target_document_id, relation_type) "
        "DO UPDATE SET context=EXCLUDED.context, weight=EXCLUDED.weight",
        (relation_id, auth["tenant"], doc_id, body.target_document_id, body.relation_type, body.context, body.weight),
    )
    audit(db, auth, "document.relation.create", "document", doc_id, {"target": body.target_document_id, "relation_type": body.relation_type})
    db.commit()
    row = db.execute(
        "SELECT r.id, r.relation_type, r.context, r.weight, r.created_at, "
        "d.id AS document_id, d.filename, d.version, d.status "
        "FROM document_relations r "
        "JOIN documents d ON d.id = r.target_document_id AND d.tenant_id = r.tenant_id "
        "WHERE r.id=? AND r.tenant_id=?",
        (relation_id, auth["tenant"]),
    ).fetchone()
    return _relation_payload(dict(row))


@router.delete("/api/documents/{doc_id}/relations/{relation_id}", status_code=204)
def delete_document_relation(doc_id: str, relation_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _require_document_read(db, auth, doc_id)
    result = db.execute(
        "DELETE FROM document_relations WHERE id=? AND tenant_id=? AND source_document_id=?",
        (relation_id, auth["tenant"], doc_id),
    )
    if result.rowcount == 0:
        raise HTTPException(404, "Relation not found")
    audit(db, auth, "document.relation.delete", "document", doc_id, {"relation_id": relation_id})
    db.commit()


@router.get("/api/documents/{doc_id}/graph", response_model=DocumentGraph, response_model_exclude_unset=True)
def document_graph(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """围绕当前文档的局部知识图谱：文档关系 + 实体提及 + 共享实体的邻居文档。

    返回统一的 ``{nodes, edges}`` 结构，节点 id 用 ``doc:`` / ``entity:`` 前缀
    区分类型；前端按此渲染，不依赖图数据库。
    """
    _require_document_read(db, auth, doc_id)
    tenant = auth["tenant"]

    nodes: list[dict] = []
    edges: list[dict] = []
    node_ids: set[str] = set()
    edge_keys: set[tuple[str, str, str]] = set()

    def add_document_node(document_id: str, filename: str, version: int, status: str, central: bool = False) -> None:
        nid = f"doc:{document_id}"
        if nid in node_ids:
            return
        node_ids.add(nid)
        nodes.append({"id": nid, "kind": "document", "label": filename, "version": version, "status": status, "central": central})

    def add_entity_node(entity_id: str, name: str, entity_type: str) -> None:
        nid = f"entity:{entity_id}"
        if nid in node_ids:
            return
        node_ids.add(nid)
        nodes.append({"id": nid, "kind": "entity", "label": name, "type": entity_type})

    def add_edge(source: str, target: str, relation: str, kind: str) -> None:
        key = (source, target, relation)
        if key in edge_keys:
            return
        edge_keys.add(key)
        edges.append({"source": source, "target": target, "relation": relation, "kind": kind})

    document = db.execute(
        "SELECT id,filename,version,status FROM documents WHERE id=? AND tenant_id=?",
        (doc_id, tenant),
    ).fetchone()
    if not document:
        raise HTTPException(404, "Document not found")
    center = f"doc:{doc_id}"
    add_document_node(document["id"], document["filename"], document["version"], document["status"], central=True)

    # 文档级关系：正向引用与反向链接。
    for row in db.execute(
        "SELECT r.target_document_id AS did, r.relation_type, d.filename, d.version, d.status "
        "FROM document_relations r JOIN documents d ON d.id=r.target_document_id AND d.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND r.source_document_id=?",
        (tenant, doc_id),
    ).fetchall():
        add_document_node(row["did"], row["filename"], row["version"], row["status"])
        add_edge(center, f"doc:{row['did']}", row["relation_type"], "document")

    for row in db.execute(
        "SELECT r.source_document_id AS did, r.relation_type, d.filename, d.version, d.status "
        "FROM document_relations r JOIN documents d ON d.id=r.source_document_id AND d.tenant_id=r.tenant_id "
        "WHERE r.tenant_id=? AND r.target_document_id=?",
        (tenant, doc_id),
    ).fetchall():
        add_document_node(row["did"], row["filename"], row["version"], row["status"])
        add_edge(f"doc:{row['did']}", center, row["relation_type"], "document")

    # 实体提及：当前文档直接提到的实体。
    for row in db.execute(
        "SELECT e.id AS eid, e.name, e.entity_type FROM entities e "
        "JOIN document_entities de ON de.entity_id=e.id AND de.tenant_id=e.tenant_id "
        "WHERE de.document_id=? AND de.tenant_id=? LIMIT 40",
        (doc_id, tenant),
    ).fetchall():
        add_entity_node(row["eid"], row["name"], row["entity_type"])
        add_edge(center, f"entity:{row['eid']}", "mentions", "entity")

    # 共享实体的邻居文档：与当前文档提到同一实体的其它文档（一跳扩展）。
    for row in db.execute(
        "SELECT de2.document_id AS did, e.id AS eid, e.name, e.entity_type, d.filename, d.version, d.status "
        "FROM document_entities de "
        "JOIN document_entities de2 ON de2.entity_id=de.entity_id AND de2.tenant_id=de.tenant_id "
        "JOIN entities e ON e.id=de.entity_id AND e.tenant_id=de.tenant_id "
        "JOIN documents d ON d.id=de2.document_id AND d.tenant_id=de2.tenant_id "
        "WHERE de.document_id=? AND de.tenant_id=? AND de2.document_id != ? "
        "ORDER BY de2.weight DESC LIMIT 30",
        (doc_id, tenant, doc_id),
    ).fetchall():
        add_entity_node(row["eid"], row["name"], row["entity_type"])
        add_document_node(row["did"], row["filename"], row["version"], row["status"])
        add_edge(center, f"entity:{row['eid']}", "mentions", "entity")
        add_edge(f"doc:{row['did']}", f"entity:{row['eid']}", "mentions", "entity")

    return {"nodes": nodes, "edges": edges}


@router.post("/api/knowledge-bases/{kb_id}/ingest-url", status_code=201, response_model=IngestUrlResult, response_model_exclude_unset=True)
async def ingest_url(kb_id: str, body: IngestUrlRequest, auth=Depends(current_user), db=Depends(get_db)):
    """从外部网页抓取正文，作为带来源元数据的文档入库（Web Clipper）。

    抓取走 ``web_search.fetch.fetch_document``（含 SSRF 校验），正文直接写入
    ``documents.content``，复用 ``dispatch_ingestion`` 进入既有异步解析链路。
    """
    owned_kb(db, auth["tenant"], kb_id)
    try:
        doc = await fetch_document(body.url)
    except UnsafeURLError as error:
        raise HTTPException(400, str(error)) from error
    except FetchError as error:
        raise HTTPException(422, str(error)) from error

    def _store() -> dict:
        """抓取完成后的写库段。"""
        filename = (doc.title or "网页导入")[:255].strip() or "网页导入"
        existing = db.execute(
            "SELECT MAX(version) FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND filename=?",
            (auth["tenant"], kb_id, filename),
        ).fetchone()[0]
        version, doc_id = (existing or 0) + 1, str(uuid.uuid4())
        content = doc.content
        metadata = {
            "title": doc.title,
            "source": {"type": "url", "url": doc.url},
            "imported_from": "web_clipper",
        }
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,metadata,created_by) "
            "VALUES(?,?,?,?,?,?,?,?,'queued',?,?,?,?)",
            (doc_id, auth["tenant"], kb_id, filename, doc.media_type or "text/html", content,
             len(content.encode("utf-8")), version, doc.content_hash, f"url://{doc.url}", metadata, auth["sub"]),
        )
        row = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
        audit(db, auth, "document.ingest_url", "document", doc_id, {"url": doc.url, "kb_id": kb_id})
        status = dispatch_ingestion(db, auth["tenant"], row)
        db.commit()
        return {"id": doc_id, "filename": row["filename"], "version": version, "status": status, "title": doc.title}

    return await run_in_threadpool(_store)


@router.post("/api/documents/{doc_id}/restore/{version}", status_code=201, response_model=RestoredDocumentResult, response_model_exclude_unset=True)
def restore_document_version(doc_id: str, version: int, auth=Depends(current_user), db=Depends(get_db)):
    """把历史版本恢复为最新版本：复制其正文与元数据，作为一个新版本重新入库。

    不覆盖旧版本，而是追加新版本（version = max + 1），保留完整版本链，
    使"恢复到 v2"本身也成为一个可被追溯、可被再次对比的 v4。
    """
    _require_document_read(db, auth, doc_id)
    tenant = auth["tenant"]
    anchor = db.execute(
        "SELECT id,filename,knowledge_base_id FROM documents WHERE id=? AND tenant_id=?",
        (doc_id, tenant),
    ).fetchone()
    if not anchor:
        raise HTTPException(404, "Document not found")

    target = db.execute(
        "SELECT * FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND filename=? AND version=?",
        (tenant, anchor["knowledge_base_id"], anchor["filename"], version),
    ).fetchone()
    if not target:
        raise HTTPException(404, f"Version {version} not found")

    latest = db.execute(
        "SELECT MAX(version) FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND filename=?",
        (tenant, anchor["knowledge_base_id"], anchor["filename"]),
    ).fetchone()[0]
    if version >= int(latest or 0):
        raise HTTPException(400, "Version is already the latest")

    content = target["content"]
    if not content:
        raise HTTPException(422, "That version has no restorable content")

    new_version = int(latest) + 1
    new_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,metadata,created_by) "
        "VALUES(?,?,?,?,?,?,?,?,'queued',?,?,?,?)",
        (new_id, tenant, anchor["knowledge_base_id"], anchor["filename"], target["media_type"],
         content, target["byte_size"], new_version, target["checksum"],
         f"restore://v{version}", target["metadata"], auth["sub"]),
    )
    row = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (new_id, tenant)).fetchone()
    audit(db, auth, "document.restore", "document", new_id, {"from_version": version, "source_document_id": doc_id})
    status = dispatch_ingestion(db, tenant, row)
    db.commit()
    return {"id": new_id, "filename": anchor["filename"], "version": new_version, "restored_from": version, "status": status}
