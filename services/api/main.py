from __future__ import annotations

import os
import re
import uuid
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from services.api.database import get_db, initialize
from services.api.ingestion import extract_text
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
    return user_row(db, auth["sub"])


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
    db.commit()
    return owned_kb(db, auth["tenant"], kb_id)


@app.delete("/api/knowledge-bases/{kb_id}", status_code=204)
def delete_knowledge_base(kb_id: str, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    db.execute("DELETE FROM knowledge_bases WHERE id=? AND tenant_id=?", (kb_id, auth["tenant"]))
    db.commit()


@app.get("/api/knowledge-bases/{kb_id}/documents")
def list_documents(kb_id: str, auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    rows = db.execute(
        "SELECT id,filename,media_type,byte_size,created_at FROM documents "
        "WHERE knowledge_base_id=? AND tenant_id=? ORDER BY created_at DESC",
        (kb_id, auth["tenant"]),
    ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/knowledge-bases/{kb_id}/documents", status_code=201)
async def upload_document(kb_id: str, file: UploadFile = File(...), auth=Depends(current_user), db=Depends(get_db)):
    owned_kb(db, auth["tenant"], kb_id)
    max_bytes = int(os.getenv("IPX_MAX_UPLOAD_MB", "20")) * 1024 * 1024
    content, byte_size = await extract_text(file, max_bytes)
    doc_id = str(uuid.uuid4())
    filename = (file.filename or "document").replace("\\", "/").split("/")[-1][:255]
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size) VALUES(?,?,?,?,?,?,?)",
        (doc_id, auth["tenant"], kb_id, filename, file.content_type or "application/octet-stream", content, byte_size),
    )
    db.commit()
    return {"id": doc_id, "filename": filename, "byte_size": byte_size, "status": "indexed"}


@app.delete("/api/documents/{doc_id}", status_code=204)
def delete_document(doc_id: str, auth=Depends(current_user), db=Depends(get_db)):
    result = db.execute("DELETE FROM documents WHERE id=? AND tenant_id=?", (doc_id, auth["tenant"]))
    if result.rowcount == 0:
        raise HTTPException(404, "Document not found")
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
