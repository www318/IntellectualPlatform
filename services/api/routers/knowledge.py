"""Knowledge base, document upload and retrieval routes."""
from __future__ import annotations

import hashlib
import os
import uuid

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import JSONResponse, Response

from services.api import document_versions, object_storage
from services.api.database import get_db
from services.api.document_acl import document_acl_entries, replace_document_acl, visible_document_ids
from services.api.ingestion import extract_payload, extract_text
from services.api.routers.common import audit, dispatch_ingestion, knowledge_answer, owned_kb
from services.api.routers.models import DocumentAclRequest, KnowledgeBaseRequest, PresignUploadRequest, QueryRequest
from services.api.security import current_user
from packages.connector_hub.models import AclEntry

router = APIRouter()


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
        raise HTTPException(404, "Document not found")


@router.get("/api/knowledge-bases")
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


@router.post("/api/knowledge-bases", status_code=201)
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


@router.get("/api/knowledge-bases/{kb_id}/documents")
def list_documents(kb_id: str, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    rows = db.execute(
        "SELECT id,filename,media_type,byte_size,version,status,checksum,chunk_count,index_error,created_at FROM documents "
        "WHERE knowledge_base_id=? AND tenant_id=? ORDER BY created_at DESC",
        (kb_id, auth["tenant"]),
    ).fetchall()
    if _can_manage_documents(db, auth):
        return [dict(row) for row in rows]
    visible = visible_document_ids(db, auth["tenant"], auth["sub"], [str(row["id"]) for row in rows])
    return [dict(row) for row in rows if str(row["id"]) in visible]


@router.post("/api/knowledge-bases/{kb_id}/uploads/presign", status_code=201)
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


@router.get("/api/documents/{doc_id}/versions")
def list_document_versions(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """同一份文件的全部历史版本；同名文件重新上传即产生新版本。"""
    _require_document_read(db, auth, doc_id)
    try:
        return document_versions.list_versions(db, auth["tenant"], doc_id)
    except document_versions.VersionNotFound as error:
        raise HTTPException(404, str(error)) from error


@router.get("/api/documents/{doc_id}/versions/{from_version}/diff/{to_version}")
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


@router.get("/api/documents/{doc_id}/download-url")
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


@router.get("/api/documents/{doc_id}/source-link")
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


@router.get("/api/documents/{doc_id}")
def get_document(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute(
        "SELECT id,filename,media_type,byte_size,version,status,checksum,chunk_count,index_error,created_at "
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


@router.post("/api/knowledge-bases/{kb_id}/documents", status_code=201)
async def upload_document(kb_id: str, file: UploadFile = File(...), auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    max_bytes = int(os.getenv("IPX_MAX_UPLOAD_MB", "20")) * 1024 * 1024
    content, byte_size = await extract_text(file, max_bytes)
    doc_id = str(uuid.uuid4())
    filename = (file.filename or "document").replace("\\", "/").split("/")[-1][:255]
    existing = db.execute(
        "SELECT MAX(version) FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND filename=?",
        (auth["tenant"], kb_id, filename),
    ).fetchone()[0]
    version = (existing or 0) + 1
    await file.seek(0)
    payload = await file.read()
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
    result = db.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"]))
    if result.rowcount == 0:
        raise HTTPException(404, "Document not found")
    try:
        from services.api.vector_store import get_vector_store
        get_vector_store().delete_document(auth["tenant"], doc_id)
    except Exception:
        pass
    try:
        from services.api.lexical_store import get_lexical_store
        get_lexical_store().delete_document(auth["tenant"], doc_id)
    except Exception:
        pass
    audit(db, auth, "delete", "document", doc_id)
    db.commit()


@router.get("/api/documents/{doc_id}/acl")
def get_document_acl(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    from services.api.routers.common import require_admin

    require_admin(db, auth)
    row = db.execute("SELECT id FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    return [entry.to_dict() for entry in document_acl_entries(db, auth["tenant"], doc_id)]


@router.put("/api/documents/{doc_id}/acl")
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


@router.post("/api/knowledge-bases/{kb_id}/query")
def query_knowledge_base(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    result = knowledge_answer(db, auth["tenant"], kb_id, body.question, body.limit, auth["sub"], body.agent_id)
    return {"question": body.question, "answer": result["answer"], "citations": result["citations"], "mode": result["mode"]}
