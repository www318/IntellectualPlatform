from __future__ import annotations

import os
import re
import hashlib
import json
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from services.api.database import get_db, initialize
from services.api.ingestion import extract_payload, extract_text
from services.api import object_storage
from services.api.retrieval import answer, search
from services.api.security import current_user, hash_password, issue_token, verify_password
from services.agent_runtime.core import ToolRegistry, run_knowledge_agent


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    yield


app = FastAPI(title="IPX API", version="0.1.0", description="Enterprise Knowledge & Agent Platform", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("IPX_CORS_ORIGINS", "http://localhost:8000").split(","),
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
class RegisterRequest(BaseModel):
    tenant_name: str = Field(min_length=2, max_length=120)
    name: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=200)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address")
        return value


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address")
        return value


class KnowledgeBaseRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)


class QueryRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)


class OrganizationRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)


class PresignUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    media_type: str = Field(min_length=1, max_length=160)
    byte_size: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")


def audit(db, auth, action: str, resource_type: str, resource_id: str, details: dict | None = None):
    db.execute(
        "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id,details) VALUES(?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), auth["tenant"], auth["sub"], action, resource_type, resource_id, json.dumps(details or {}, ensure_ascii=False)),
    )


def require_admin(db, auth):
    row = db.execute(
        "SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id "
        "WHERE ur.user_id=? AND r.tenant_id=? AND r.name='admin'",
        (auth["sub"], auth["tenant"]),
    ).fetchone()
    if not row:
        raise HTTPException(403, "Tenant administrator role required")


def user_row(db, user_id: str):
    row = db.execute(
        "SELECT id, tenant_id, email, display_name FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    if not row:
        raise HTTPException(401, "User no longer exists")
    return dict(row)


def owned_kb(db, tenant_id: str, kb_id: str):
    row = db.execute(
        "SELECT id, name, description, created_at FROM knowledge_bases WHERE id=? AND tenant_id=?",
        (kb_id, tenant_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Knowledge base not found")
    return dict(row)


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "ipx-api", "version": app.version}


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterRequest, db=Depends(get_db)):
    email = body.email.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", body.tenant_name.lower()).strip("-")[:80] or str(uuid.uuid4())
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, body.tenant_name, f"{slug}-{tenant_id[:8]}"))
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, email, body.name, hash_password(body.password)),
        )
        role_id = str(uuid.uuid4())
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
        db.execute("INSERT INTO user_roles(user_id,role_id) VALUES(?,?)", (user_id, role_id))
        db.execute(
            "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id) VALUES(?,?,?,'register','tenant',?)",
            (str(uuid.uuid4()), tenant_id, user_id, tenant_id),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(409, "Could not create account") from exc
    return {"access_token": issue_token(user_id, tenant_id), "token_type": "bearer", "user": {"id": user_id, "tenant_id": tenant_id, "email": email, "name": body.name}}


@app.post("/api/auth/login")
def login(body: LoginRequest, db=Depends(get_db)):
    row = db.execute("SELECT * FROM users WHERE email=?", (body.email.lower().strip(),)).fetchone()
    if not row or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(401, "Email or password is incorrect")
    return {"access_token": issue_token(row["id"], row["tenant_id"]), "token_type": "bearer", "user": {"id": row["id"], "tenant_id": row["tenant_id"], "email": row["email"], "name": row["display_name"]}}


@app.get("/api/auth/me")
def me(auth=Depends(current_user), db=Depends(get_db)):
    user = user_row(db, auth["sub"])
    user["roles"] = [row[0] for row in db.execute(
        "SELECT r.name FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.user_id=? AND r.tenant_id=?",
        (auth["sub"], auth["tenant"]),
    ).fetchall()]
    return user


@app.get("/api/organizations")
def list_organizations(auth=Depends(current_user), db=Depends(get_db)):
    return [dict(row) for row in db.execute(
        "SELECT o.*, COUNT(d.id) AS department_count FROM organizations o "
        "LEFT JOIN departments d ON d.organization_id=o.id WHERE o.tenant_id=? "
        "GROUP BY o.id ORDER BY o.created_at", (auth["tenant"],)
    ).fetchall()]


@app.post("/api/organizations", status_code=201)
def create_organization(body: OrganizationRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    org_id = str(uuid.uuid4())
    try:
        db.execute("INSERT INTO organizations(id,tenant_id,name) VALUES(?,?,?)", (org_id, auth["tenant"], body.name))
        audit(db, auth, "create", "organization", org_id, {"name": body.name})
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(409, "Organization name already exists") from exc
    return {"id": org_id, "name": body.name}


@app.get("/api/audit-logs")
def list_audit_logs(limit: int = 100, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    limit = max(1, min(limit, 500))
    return [dict(row) for row in db.execute(
        "SELECT id,user_id,action,resource_type,resource_id,details,created_at FROM audit_logs "
        "WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?", (auth["tenant"], limit)
    ).fetchall()]


@app.get("/api/knowledge-bases")
def list_knowledge_bases(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT k.*, COUNT(d.id) AS document_count FROM knowledge_bases k "
        "LEFT JOIN documents d ON d.knowledge_base_id=k.id AND d.tenant_id=k.tenant_id "
        "WHERE k.tenant_id=? GROUP BY k.id ORDER BY k.created_at DESC", (auth["tenant"],)
    ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/knowledge-bases", status_code=201)
def create_knowledge_base(body: KnowledgeBaseRequest, auth=Depends(current_user), db=Depends(get_db)):
    kb_id = str(uuid.uuid4())
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,description) VALUES(?,?,?,?)", (kb_id, auth["tenant"], body.name, body.description))
    audit(db, auth, "create", "knowledge_base", kb_id, {"name": body.name})
    db.commit()
    return owned_kb(db, auth["tenant"], kb_id)


@app.delete("/api/knowledge-bases/{kb_id}", status_code=204)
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


@app.get("/api/knowledge-bases/{kb_id}/documents")
def list_documents(kb_id: str, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    rows = db.execute(
        "SELECT id,filename,media_type,byte_size,version,status,checksum,created_at FROM documents "
        "WHERE knowledge_base_id=? AND tenant_id=? ORDER BY created_at DESC",
        (kb_id, auth["tenant"]),
    ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/knowledge-bases/{kb_id}/uploads/presign", status_code=201)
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
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key) "
        "VALUES(?,?,?,?,?,'',?,?,'upload_pending',?,?)",
        (doc_id, auth["tenant"], kb_id, filename, body.media_type, body.byte_size, version, body.sha256.lower(), key),
    )
    audit(db, auth, "upload.presign", "document", doc_id, {"filename": filename, "version": version, "object_key": key})
    db.commit()
    return {"document_id": doc_id, "upload_url": upload_url, "method": "PUT", "expires_in": 900,
            "headers": {"Content-Type": body.media_type, "x-amz-meta-sha256": body.sha256.lower()}}


@app.post("/api/documents/{doc_id}/complete")
def complete_document_upload(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    if row["status"] == "indexed":
        return {"id": doc_id, "status": "indexed", "byte_size": row["byte_size"], "checksum": row["checksum"]}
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
    db.execute("UPDATE documents SET content=?,byte_size=?,status='indexed' WHERE id=? AND tenant_id=?", (content, byte_size, doc_id, auth["tenant"]))
    audit(db, auth, "upload.complete", "document", doc_id, {"byte_size": byte_size, "checksum": actual_checksum})
    db.commit()
    return {"id": doc_id, "filename": row["filename"], "byte_size": byte_size, "version": row["version"], "checksum": actual_checksum, "status": "indexed"}


@app.get("/api/documents/{doc_id}/download-url")
def document_download_url(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT filename,object_key,status FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    if not row["object_key"] or row["status"] != "indexed":
        raise HTTPException(409, "Document object is not available")
    try:
        return {"download_url": object_storage.presign_get(row["object_key"], row["filename"]), "expires_in": 900}
    except Exception as error:
        raise HTTPException(503, "Object storage is unavailable") from error


@app.post("/api/knowledge-bases/{kb_id}/documents", status_code=201)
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
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key) VALUES(?,?,?,?,?,?,?,?,'indexed',?,?)",
        (doc_id, auth["tenant"], kb_id, filename, file.content_type or "application/octet-stream", content, byte_size, version, checksum, key),
    )
    audit(db, auth, "upload", "document", doc_id, {"filename": filename, "version": version, "checksum": checksum})
    db.commit()
    return {"id": doc_id, "filename": filename, "byte_size": byte_size, "version": version, "checksum": checksum, "status": "indexed"}


@app.delete("/api/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT object_key FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Document not found")
    try:
        object_storage.delete_object(row["object_key"])
    except Exception as error:
        raise HTTPException(503, "Could not remove document object") from error
    result = db.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"]))
    if result.rowcount == 0:
        raise HTTPException(404, "Document not found")
    audit(db, auth, "delete", "document", doc_id)
    db.commit()


@app.post("/api/knowledge-bases/{kb_id}/query")
def query_knowledge_base(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    docs = [dict(row) for row in db.execute(
        "SELECT id,filename,content FROM documents WHERE knowledge_base_id=? AND tenant_id=?",
        (kb_id, auth["tenant"]),
    ).fetchall()]
    hits = search(body.question, docs, body.limit)
    return {"question": body.question, "answer": answer(body.question, hits), "citations": hits, "mode": "extractive"}


@app.get("/api/agent/tools")
def list_agent_tools(auth=Depends(current_user)):
    registry = ToolRegistry()
    registry.register("knowledge_search", "Search documents in the selected knowledge base", lambda **_: None)
    return {"tools": registry.describe()}


@app.post("/api/knowledge-bases/{kb_id}/agent")
def run_agent(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    docs = [dict(row) for row in db.execute(
        "SELECT id,filename,content FROM documents WHERE knowledge_base_id=? AND tenant_id=?",
        (kb_id, auth["tenant"]),
    ).fetchall()]
    registry = ToolRegistry()
    registry.register(
        "knowledge_search", "Search documents in the selected knowledge base",
        lambda question: {
            "answer": answer(question, (hits := search(question, docs, body.limit))),
            "citations": hits,
        },
    )
    return {"question": body.question, **run_knowledge_agent(body.question, registry), "mode": "tool-runtime"}


STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
