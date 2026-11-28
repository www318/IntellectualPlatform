from __future__ import annotations

import os
import re
import hashlib
import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from services.api.database import get_db, initialize, is_postgres, seed_agent_platform, set_tenant_context
from services.api.ingestion import extract_payload, extract_text
from services.api import object_storage
from services.api.retrieval import answer, search
from services.api.tool_sync import synchronize_server_tools
from services.api.security import current_user, hash_password, issue_token, verify_password
from services.agent_runtime.core import RunState, ToolRegistry, run_knowledge_agent
from services.agent_runtime.mcp_client import call_ipx_tool
from services.agent_runtime.mcp_client import call_tool as call_remote_tool, discover_tools, validate_server_url
from services.agent_runtime.mcp_gateway import (
    GatewayError,
    bind_tool_to_agent,
    list_endpoint_health,
    probe_endpoint,
    register_endpoint,
    sync_endpoint_tools,
)
from services.agent_runtime.approval_gate import needs_approval, snapshot_digest
from services.agent_runtime.mcp_gateway import call_remote_tool as call_endpoint_tool
from services.agent_runtime.execution import make_executor, result_to_answer, result_to_citations
from services.agent_runtime.orchestrator import execute_plan, summarize
from services.agent_runtime.planner import build_plan
from services.agent_runtime.durable import durable_executor, load_checkpoint, save_checkpoint
from services.agent_runtime.orchestrator import Plan, PlanStep
from services.workflow_engine.workflow_dag import compile_definition


class WorkflowDefinitionRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=1000)
    definition: dict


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
    allow_headers=["Authorization", "Content-Type", "MCP-Protocol-Version", "MCP-Session-Id"],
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
    tenant_slug: str | None = Field(default=None, min_length=2, max_length=120)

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
    conversation_id: str | None = Field(default=None, max_length=64)
    agent_id: str | None = None


class AgentRunRequest(BaseModel):
    knowledge_base_id: str
    agent_id: str | None = None
    question: str = Field(min_length=2, max_length=2000)
    limit: int = Field(default=5, ge=1, le=20)
    conversation_id: str | None = Field(default=None, max_length=64)


class AgentCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=1000)
    tool_ids: list[str] = Field(default_factory=list, max_length=40)
    max_steps: int = Field(default=8, ge=1, le=32)


class AgentToolBindingRequest(BaseModel):
    enabled: bool = True
    requires_approval: bool = False


class McpServerCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    endpoint_url: str = Field(min_length=10, max_length=2048)
    auth_env: str = Field(default="", pattern=r"^(|IPX_MCP_TOKEN_[A-Z0-9_]+)$")


class SyncMcpServerRequest(BaseModel):
    pass


class McpEndpointCreateRequest(BaseModel):
    """Registration payload for a remote MCP endpoint (WP11.4)."""

    name: str = Field(min_length=2, max_length=100)
    endpointUrl: str = Field(min_length=10, max_length=2048)
    authSecretRef: str = Field(default="", pattern=r"^(|IPX_TOOL_SECRET_[A-Z0-9_]+|IPX_MCP_TOKEN_[A-Z0-9_]+)$")
    protocolVersion: str = Field(default="", max_length=32)


class ToolApprovalDecisionRequest(BaseModel):
    decision: str = Field(pattern=r"^(approved|rejected)$")
    reason: str = Field(default="", max_length=500)


class FeishuUserMappingRequest(BaseModel):
    open_id: str = Field(min_length=3, max_length=160)
    user_id: str
    default_knowledge_base_id: str | None = None


class FeishuChatBindingRequest(BaseModel):
    chat_id: str = Field(min_length=3, max_length=160)
    knowledge_base_id: str
    enabled: bool = True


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


def db_datetime(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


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


@app.get("/api/v1/workflows")
@app.get("/v1/workflows")
def list_workflows(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute(
        "SELECT d.id,d.name,d.description,d.active_version,d.created_at,d.updated_at,"
        "(SELECT COUNT(*) FROM workflow_runs r WHERE r.workflow_id=d.id AND r.tenant_id=d.tenant_id) AS run_count "
        "FROM workflow_definitions d WHERE d.tenant_id=? ORDER BY d.updated_at DESC,d.created_at DESC",
        (auth["tenant"],),
    ).fetchall()
    return [dict(row) for row in rows]


@app.post("/v1/workflows", status_code=201)
@app.post("/api/v1/workflows", status_code=201)
def create_workflow(body: WorkflowDefinitionRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    try:
        compile_definition(body.definition)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, str(error)) from error
    workflow_id = str(uuid.uuid4())
    db.execute("INSERT INTO workflow_definitions(id,tenant_id,name,description,created_by) VALUES(?,?,?,?,?)", (workflow_id, auth["tenant"], body.name, body.description, auth["sub"]))
    db.commit()
    return {"id": workflow_id, "name": body.name, "active_version": 0}


@app.post("/v1/workflows/{workflow_id}/versions", status_code=201)
@app.post("/api/v1/workflows/{workflow_id}/versions", status_code=201)
def publish_workflow(workflow_id: str, body: dict, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    workflow = db.execute("SELECT * FROM workflow_definitions WHERE id=? AND tenant_id=?", (workflow_id, auth["tenant"])).fetchone()
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    try:
        compile_definition(body)
    except (ValueError, TypeError) as error:
        raise HTTPException(422, str(error)) from error
    version = workflow["active_version"] + 1
    definition_json = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(definition_json.encode()).hexdigest()
    version_id = str(uuid.uuid4())
    db.execute("INSERT INTO workflow_definition_versions(id,tenant_id,workflow_id,version,definition_json,definition_sha256,created_by) VALUES(?,?,?,?,?,?,?)", (version_id, auth["tenant"], workflow_id, version, definition_json, digest, auth["sub"]))
    db.execute("UPDATE workflow_definitions SET active_version=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (version, workflow_id))
    db.commit()
    return {"id": version_id, "workflow_id": workflow_id, "version": version, "sha256": digest}


@app.post("/v1/workflows/{workflow_id}/runs", status_code=202)
@app.post("/api/v1/workflows/{workflow_id}/runs", status_code=202)
async def start_workflow(workflow_id: str, body: dict | None = None, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute("SELECT v.* FROM workflow_definitions d JOIN workflow_definition_versions v ON v.workflow_id=d.id AND v.tenant_id=d.tenant_id AND v.version=d.active_version WHERE d.id=? AND d.tenant_id=?", (workflow_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(409, "Workflow has no published version")
    run_id = str(uuid.uuid4())
    temporal_id = f"ipx-dag-{run_id}"
    db.execute("INSERT INTO workflow_runs(id,tenant_id,workflow_id,version_id,version,started_by,temporal_workflow_id,status,input_json) VALUES(?,?,?,?,?,?,?,'QUEUED',?)", (run_id, auth["tenant"], workflow_id, row["id"], row["version"], auth["sub"], temporal_id, json.dumps(body or {}, ensure_ascii=False)))
    db.commit()
    try:
        from temporalio.client import Client
        from services.workflow_engine.dag_activities import DagWorkflow
        client = await Client.connect(os.getenv("IPX_TEMPORAL_ADDRESS", "temporal:7233"))
        definition = json.loads(row["definition_json"])
        payload = {"run_id": run_id, "tenant_id": auth["tenant"], "definition": definition, "input": body or {}}
        await client.start_workflow(DagWorkflow.run, payload, id=temporal_id, task_queue="ipx-dag-workflows")
    except Exception as error:
        db.execute("UPDATE workflow_runs SET status='DISPATCH_FAILED',error=? WHERE id=?", (str(error)[:1000], run_id))
        db.commit()
        raise HTTPException(503, "Could not dispatch workflow") from error
    return {"run_id": run_id, "workflow_id": workflow_id, "version": row["version"], "status": "QUEUED"}


@app.get("/v1/workflows/runs/{run_id}")
@app.get("/api/v1/workflows/runs/{run_id}")
def get_workflow_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT * FROM workflow_runs WHERE id=? AND tenant_id=?", (run_id, auth["tenant"])).fetchone()
    if not row:
        raise HTTPException(404, "Workflow run not found")
    if row["started_by"] != auth["sub"]:
        require_admin(db, auth)
    nodes = db.execute("SELECT node_id,node_type,status,input_json,output_json,error,attempt_count,started_at,completed_at FROM workflow_node_runs WHERE workflow_run_id=? ORDER BY started_at,node_id", (run_id,)).fetchall()
    return {**dict(row), "input": json.loads(row["input_json"]), "result": json.loads(row["result_json"]), "nodes": [{**dict(node), "input": json.loads(node["input_json"]), "output": json.loads(node["output_json"])} for node in nodes]}


@app.get("/api/v1/workflows/{workflow_id}/runs")
def list_workflow_runs(workflow_id: str, limit: int = 20, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    if not 1 <= limit <= 100:
        raise HTTPException(422, "limit must be between 1 and 100")
    workflow = db.execute("SELECT 1 FROM workflow_definitions WHERE id=? AND tenant_id=?", (workflow_id, auth["tenant"])).fetchone()
    if not workflow:
        raise HTTPException(404, "Workflow not found")
    rows = db.execute(
        "SELECT id,version,status,started_by,started_at,completed_at,error FROM workflow_runs "
        "WHERE workflow_id=? AND tenant_id=? ORDER BY started_at DESC LIMIT ?",
        (workflow_id, auth["tenant"], limit),
    ).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterRequest, db=Depends(get_db)):
    email = body.email.lower().strip()
    slug = re.sub(r"[^a-z0-9]+", "-", body.tenant_name.lower()).strip("-")[:80] or str(uuid.uuid4())
    tenant_id, user_id = str(uuid.uuid4()), str(uuid.uuid4())
    try:
        db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant_id, body.tenant_name, f"{slug}-{tenant_id[:8]}"))
        set_tenant_context(db, tenant_id)
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
            (user_id, tenant_id, email, body.name, hash_password(body.password)),
        )
        role_id = str(uuid.uuid4())
        db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'admin')", (role_id, tenant_id))
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        seed_agent_platform(db, tenant_id, user_id)
        db.execute(
            "INSERT INTO audit_logs(id,tenant_id,user_id,action,resource_type,resource_id) VALUES(?,?,?,'register','tenant',?)",
            (str(uuid.uuid4()), tenant_id, user_id, tenant_id),
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        raise HTTPException(409, "Could not create account") from exc
    return {"access_token": issue_token(user_id, tenant_id), "token_type": "bearer", "tenant_slug": f"{slug}-{tenant_id[:8]}", "user": {"id": user_id, "tenant_id": tenant_id, "email": email, "name": body.name}}


@app.post("/api/auth/login")
def login(body: LoginRequest, db=Depends(get_db)):
    if is_postgres() and not body.tenant_slug:
        raise HTTPException(422, "tenant_slug is required for PostgreSQL tenant-scoped login")
    if body.tenant_slug:
        tenant = db.execute("SELECT id FROM tenants WHERE slug=? AND status='active'", (body.tenant_slug.lower().strip(),)).fetchone()
        if not tenant:
            raise HTTPException(401, "Email or password is incorrect")
        tenant_id = tenant["id"]
        set_tenant_context(db, tenant_id)
        row = db.execute("SELECT * FROM users WHERE tenant_id=? AND email=?", (tenant_id, body.email.lower().strip())).fetchone()
    else:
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
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,description,created_by) VALUES(?,?,?,?,?)", (kb_id, auth["tenant"], body.name, body.description, auth["sub"]))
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
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) "
        "VALUES(?,?,?,?,?,'',?,?,'upload_pending',?,?,?)",
        (doc_id, auth["tenant"], kb_id, filename, body.media_type, body.byte_size, version, body.sha256.lower(), key, auth["sub"]),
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
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,version,status,checksum,object_key,created_by) VALUES(?,?,?,?,?,?,?,?,'indexed',?,?,?)",
        (doc_id, auth["tenant"], kb_id, filename, file.content_type or "application/octet-stream", content, byte_size, version, checksum, key, auth["sub"]),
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
    registry.register(
        "knowledge_search", "Search authorized documents in the selected knowledge base", lambda **_: None,
        {"type": "object", "properties": {"question": {"type": "string", "minLength": 2}}, "required": ["question"], "additionalProperties": False},
    )
    return {"tools": registry.describe()}


@app.get("/api/tool-registry")
def list_tool_registry(auth=Depends(current_user), db=Depends(get_db)):
    tools = db.execute(
        "SELECT id,name,version,description,input_schema_json,transport,server_id,enabled,risk_level,created_at "
        "FROM tool_definitions WHERE tenant_id=? ORDER BY name,version DESC", (auth["tenant"],)
    ).fetchall()
    return [{**dict(tool), "input_schema": json.loads(tool["input_schema_json"])} for tool in tools]


@app.get("/api/agents")
def list_agents(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute("SELECT id,name,description,status,max_steps,created_at FROM agent_definitions WHERE tenant_id=? ORDER BY created_at", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/agents", status_code=201)
def create_agent(body: AgentCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    tool_ids = body.tool_ids
    if not tool_ids:
        default = db.execute("SELECT id FROM tool_definitions WHERE tenant_id=? AND name='knowledge_search' AND enabled=TRUE ORDER BY version DESC LIMIT 1", (auth["tenant"],)).fetchone()
        tool_ids = [default["id"]] if default else []
    if tool_ids:
        placeholders = ",".join("?" for _ in tool_ids)
        owned = db.execute(f"SELECT id FROM tool_definitions WHERE tenant_id=? AND enabled=TRUE AND id IN ({placeholders})", (auth["tenant"], *tool_ids)).fetchall()
        if len(owned) != len(set(tool_ids)):
            raise HTTPException(400, "One or more tools are unavailable in this tenant")
    agent_id = str(uuid.uuid4())
    try:
        db.execute("INSERT INTO agent_definitions(id,tenant_id,created_by,name,description,max_steps) VALUES(?,?,?,?,?,?)", (agent_id, auth["tenant"], auth["sub"], body.name.strip(), body.description, body.max_steps))
        for tool_id in set(tool_ids):
            db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id) VALUES(?,?,?,?)", (str(uuid.uuid4()), auth["tenant"], agent_id, tool_id))
        audit(db, auth, "agent.create", "agent", agent_id, {"name": body.name})
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(409, "Agent name already exists") from error
    return {"id": agent_id, "name": body.name, "status": "active", "tools": list(set(tool_ids))}


@app.put("/api/agents/{agent_id}/tools/{tool_id}")
def bind_agent_tool(agent_id: str, tool_id: str, body: AgentToolBindingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=?", (agent_id, auth["tenant"])).fetchone()
    tool = db.execute("SELECT id FROM tool_definitions WHERE id=? AND tenant_id=? AND enabled=TRUE", (tool_id, auth["tenant"])).fetchone()
    if not agent or not tool:
        raise HTTPException(404, "Agent or tool not found")
    db.execute("INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) VALUES(?,?,?,?,?,?) ON CONFLICT(agent_id,tool_id) DO UPDATE SET enabled=excluded.enabled,requires_approval=excluded.requires_approval", (str(uuid.uuid4()), auth["tenant"], agent_id, tool_id, body.enabled, body.requires_approval))
    audit(db, auth, "agent.tool.bind", "agent", agent_id, {"tool_id": tool_id, "enabled": body.enabled, "requires_approval": body.requires_approval})
    db.commit()
    return {"agent_id": agent_id, "tool_id": tool_id, "enabled": body.enabled, "requires_approval": body.requires_approval}


@app.get("/api/mcp/servers")
def list_mcp_servers(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute("SELECT s.id,s.name,s.endpoint_url,s.protocol_version,s.status,s.created_at,CASE WHEN s.auth_env='' THEN 0 ELSE 1 END AS credential_configured,(SELECT COUNT(*) FROM tool_definitions t WHERE t.server_id=s.id) AS tool_count FROM mcp_servers s WHERE s.tenant_id=? ORDER BY s.created_at DESC", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/mcp/servers", status_code=201)
async def register_mcp_server(body: McpServerCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    name = re.sub(r"[^a-z0-9_-]+", "-", body.name.lower()).strip("-_")
    if not name:
        raise HTTPException(422, "Server name must contain letters or digits")
    try:
        validate_server_url(body.endpoint_url)
        protocol, tools = await discover_tools(body.endpoint_url, body.auth_env)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        raise HTTPException(502, "Could not initialize or discover tools from the MCP server") from error
    server_id = str(uuid.uuid4())
    try:
        db.execute("INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url,auth_env,protocol_version) VALUES(?,?,?,?,?,?)", (server_id, auth["tenant"], name, body.endpoint_url, body.auth_env, protocol))
        registered = []
        for item in tools:
            remote_name = item["name"]
            local_name = f"{name}__{remote_name}"
            schema = item["inputSchema"]
            db.execute("INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name) VALUES(?,?,?,?,? ,?,'mcp',?,?)", (str(uuid.uuid4()), auth["tenant"], local_name, "1.0.0", item.get("description", "")[:1000], json.dumps(schema, ensure_ascii=False), server_id, remote_name))
            registered.append(local_name)
        audit(db, auth, "mcp.server.register", "mcp_server", server_id, {"name": name, "discovered_tool_count": len(registered)})
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(409, "Could not register MCP server; the name or tool versions may already exist") from error
    return {"id": server_id, "name": name, "protocol_version": protocol, "tools": registered}


@app.post("/api/mcp/servers/{server_id}/sync")
async def sync_mcp_server(server_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    server = db.execute("SELECT * FROM mcp_servers WHERE id=? AND tenant_id=?", (server_id, auth["tenant"])).fetchone()
    if not server:
        raise HTTPException(404, "MCP server not found")
    try:
        validate_server_url(server["endpoint_url"])
        protocol, tools = await discover_tools(server["endpoint_url"], server["auth_env"])
        summary = synchronize_server_tools(db, auth["tenant"], server, tools)
        db.execute("UPDATE mcp_servers SET protocol_version=?,status='active' WHERE id=?", (protocol, server_id))
        audit(db, auth, "mcp.server.sync", "mcp_server", server_id, {"tool_count": len(tools), **summary})
        db.commit()
    except Exception as error:
        db.rollback()
        raise HTTPException(502, "Could not synchronize tools from the MCP server") from error
    return {"id": server_id, "protocol_version": protocol, "tools": [item["name"] for item in tools], **summary}


@app.get("/api/tool-executions")
def list_tool_executions(limit: int = 100, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    limit = min(max(limit, 1), 500)
    rows = db.execute("SELECT id,agent_id,run_id,requested_by,tool_name,tool_version,endpoint_url,status,arguments_json,result_json,error,duration_ms,created_at,completed_at FROM tool_executions WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?", (auth["tenant"], limit)).fetchall()
    return [{**dict(row), "arguments": json.loads(row["arguments_json"]), "result": json.loads(row["result_json"])} for row in rows]


# ------------------------------------------------------------------
# MCP Gateway (WP11.4 / WP11.6)
# ------------------------------------------------------------------


def _internal_secret() -> str:
    secret = os.getenv("IPX_INTERNAL_HMAC_SECRET", "")
    if not secret:
        raise HTTPException(503, "IPX_INTERNAL_HMAC_SECRET is not configured")
    return secret


@app.get("/api/mcp/endpoints")
def list_mcp_endpoints(auth=Depends(current_user), db=Depends(get_db)):
    """Endpoint inventory with health status, failure count and circuit state."""
    require_admin(db, auth)
    return list_endpoint_health(db, auth["tenant"])


@app.post("/api/mcp/endpoints", status_code=201)
def register_mcp_endpoint(body: McpEndpointCreateRequest, auth=Depends(current_user), db=Depends(get_db)):
    """Register a remote MCP endpoint; the credential is referenced, never stored."""
    require_admin(db, auth)
    name = re.sub(r"[^a-z0-9_-]+", "-", body.name.lower()).strip("-_")
    if not name:
        raise HTTPException(422, "Endpoint name must contain letters or digits")
    try:
        registered = register_endpoint(
            db, auth["tenant"], name, body.endpointUrl, body.authSecretRef, body.protocolVersion
        )
    except GatewayError as error:
        raise HTTPException(error.status_code, str(error)) from error
    audit(db, auth, "mcp.endpoint.register", "mcp_endpoint", registered["id"],
          {"name": name, "endpoint_url": body.endpointUrl, "auth_secret_ref": body.authSecretRef})
    db.commit()
    return registered


@app.post("/api/mcp/endpoints/{endpoint_id}/probe")
def probe_mcp_endpoint(endpoint_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Run one health probe and persist the endpoint health and circuit state."""
    require_admin(db, auth)
    result = probe_endpoint(db, auth["tenant"], endpoint_id, _internal_secret())
    audit(db, auth, "mcp.endpoint.probe", "mcp_endpoint", endpoint_id,
          {"status": result["status"], "consecutive_failures": result["consecutive_failures"]})
    db.commit()
    return result


@app.post("/api/mcp/endpoints/{endpoint_id}/sync")
def sync_mcp_endpoint(endpoint_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """Discover the remote tools and register them as tenant tool definitions."""
    require_admin(db, auth)
    try:
        result = sync_endpoint_tools(db, auth["tenant"], endpoint_id, _internal_secret())
    except GatewayError as error:
        raise HTTPException(error.status_code, str(error)) from error
    audit(db, auth, "mcp.endpoint.sync", "mcp_endpoint", endpoint_id, {"tool_count": len(result["tools"])})
    db.commit()
    return result


@app.put("/api/agents/{agent_id}/tools/{tool_id}")
def bind_agent_tool(agent_id: str, tool_id: str, body: AgentToolBindingRequest,
                    auth=Depends(current_user), db=Depends(get_db)):
    """Bind or unbind a tool for an Agent."""
    require_admin(db, auth)
    try:
        result = bind_tool_to_agent(db, auth["tenant"], agent_id, tool_id, body.enabled, body.requires_approval)
    except GatewayError as error:
        raise HTTPException(error.status_code, str(error)) from error
    audit(db, auth, "agent.tool.bind", "agent_tool_binding", tool_id, result)
    db.commit()
    return result


@app.get("/api/tools")
def list_tenant_tools(auth=Depends(current_user), db=Depends(get_db)):
    """Every tool registered for this tenant, whether bound to an Agent or not."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.transport,t.remote_name,"
        "t.server_id,t.enabled,s.endpoint_url,(SELECT COUNT(*) FROM agent_tool_bindings b WHERE b.tool_id=t.id AND b.enabled=TRUE) "
        "AS binding_count FROM tool_definitions t LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE t.tenant_id=? ORDER BY t.name,t.version",
        (auth["tenant"],),
    ).fetchall()
    return [
        {
            "tool_id": row["id"], "name": row["name"], "version": row["version"],
            "description": row["description"], "input_schema": json.loads(row["input_schema_json"]),
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "endpoint_url": row["endpoint_url"],
            "enabled": bool(row["enabled"]), "binding_count": row["binding_count"],
        }
        for row in rows
    ]


@app.get("/api/agents/{agent_id}/tools")
def list_agent_tools(agent_id: str, auth=Depends(current_user), db=Depends(get_db)):
    """The tools bound to an Agent, with the schema the Agent may call."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.remote_name,t.transport,"
        "b.enabled,b.requires_approval,s.endpoint_url FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE b.agent_id=? AND b.tenant_id=? ORDER BY t.name",
        (agent_id, auth["tenant"]),
    ).fetchall()
    return [
        {
            "tool_id": row["id"], "name": row["name"], "version": row["version"],
            "description": row["description"], "input_schema": json.loads(row["input_schema_json"]),
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "endpoint_url": row["endpoint_url"],
            "enabled": bool(row["enabled"]), "requires_approval": bool(row["requires_approval"]),
        }
        for row in rows
    ]


@app.get("/api/tool-approvals")
def list_tool_approvals(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute("SELECT a.id,a.execution_id,a.requested_by,a.resolved_by,a.status,a.reason,a.expires_at,a.created_at,a.resolved_at,e.tool_name,e.arguments_json FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id WHERE a.tenant_id=? ORDER BY a.created_at DESC LIMIT 500", (auth["tenant"],)).fetchall()
    return [{**dict(row), "arguments": json.loads(row["arguments_json"])} for row in rows]


@app.post("/api/tool-approvals/{approval_id}/decision")
async def decide_tool_approval(approval_id: str, body: ToolApprovalDecisionRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    approval = db.execute("SELECT a.*,e.id AS execution_id,e.agent_id,e.tool_id,e.tool_name,e.arguments_json,e.tenant_id AS execution_tenant,t.transport,t.remote_name,s.endpoint_url,s.auth_env,s.protocol_version FROM tool_approvals a JOIN tool_executions e ON e.id=a.execution_id LEFT JOIN tool_definitions t ON t.id=e.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id WHERE a.id=? AND a.tenant_id=?", (approval_id, auth["tenant"])).fetchone()
    if not approval:
        raise HTTPException(404, "Approval request not found")
    if approval["status"] != "pending":
        raise HTTPException(409, "Approval has already been resolved")
    if approval["requested_by"] == auth["sub"]:
        raise HTTPException(403, "A different tenant administrator must resolve this approval")
    if approval["approver_user_id"] and approval["approver_user_id"] != auth["sub"]:
        raise HTTPException(403, "This approval is assigned to another administrator")
    digest = snapshot_digest(approval["execution_tenant"], approval["requested_by"], approval["agent_id"], approval["tool_id"], approval["tool_name"], json.loads(approval["arguments_json"]))
    if not approval["arguments_sha256"] or digest != approval["arguments_sha256"]:
        raise HTTPException(409, "Approval arguments no longer match the requested snapshot")
    authorized = db.execute(
        "SELECT 1 FROM agent_tool_bindings b JOIN agent_definitions a ON a.id=b.agent_id "
        "JOIN tool_definitions t ON t.id=b.tool_id WHERE b.tenant_id=? AND b.agent_id=? "
        "AND b.tool_id=? AND b.enabled=TRUE AND a.tenant_id=? AND a.status='active' "
        "AND t.tenant_id=? AND t.name=? AND t.enabled=TRUE",
        (auth["tenant"], approval["agent_id"], approval["tool_id"], auth["tenant"], auth["tenant"], approval["tool_name"]),
    ).fetchone()
    if not authorized:
        raise HTTPException(409, "Agent tool authorization was revoked before approval execution")
    if db_datetime(approval["expires_at"]) < datetime.now(UTC):
        db.execute("UPDATE tool_approvals SET status='expired',resolved_by=?,resolved_at=CURRENT_TIMESTAMP WHERE id=?", (auth["sub"], approval_id))
        db.execute("UPDATE tool_executions SET status='expired',completed_at=CURRENT_TIMESTAMP WHERE id=?", (approval["execution_id"],))
        db.commit()
        raise HTTPException(410, "Approval request has expired")
    temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if temporal_address:
        try:
            from temporalio.client import Client
            from services.approval_workflow.workflow import ApprovalWorkflow
            client = await Client.connect(temporal_address)
            await client.get_workflow_handle(f"ipx-approval-{approval_id}").signal(
                ApprovalWorkflow.decide, args=[body.decision.upper(), approval["arguments_sha256"], auth["sub"]]
            )
        except Exception as error:
            raise HTTPException(503, "Approval workflow is unavailable; no tool was executed") from error
        audit(db, auth, "tool.approval.signaled", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "decision": body.decision})
        db.commit()
        return {"approval_id": approval_id, "status": "decision_accepted", "workflow_id": f"ipx-approval-{approval_id}"}
    if body.decision == "rejected":
        changed = db.execute("UPDATE tool_approvals SET status='rejected',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
        if changed != 1:
            db.rollback()
            raise HTTPException(409, "Approval has already been resolved")
        db.execute("UPDATE tool_executions SET status='rejected',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (body.reason, approval["execution_id"]))
        audit(db, auth, "tool.approval.rejected", "tool_execution", approval["execution_id"], {"approval_id": approval_id, "reason": body.reason})
        db.commit()
        return {"approval_id": approval_id, "status": "rejected"}
    # Claim the approval before calling a potentially side-effecting remote MCP
    # tool. A second callback must never dispatch the same operation twice.
    changed = db.execute("UPDATE tool_approvals SET status='approved',resolved_by=?,reason=?,resolved_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'", (auth["sub"], body.reason, approval_id)).rowcount
    if changed != 1:
        db.rollback()
        raise HTTPException(409, "Approval has already been resolved")
    db.execute("UPDATE tool_executions SET status='running' WHERE id=? AND status='waiting_approval'", (approval["execution_id"],))
    db.commit()
    try:
        arguments = json.loads(approval["arguments_json"])
        if approval["transport"] == "mcp":
            validate_server_url(approval["endpoint_url"])
            result = await call_remote_tool(approval["endpoint_url"], approval["remote_name"], arguments, approval["auth_env"], approval["protocol_version"])
        elif approval["tool_name"] == "knowledge_search":
            owned_kb(db, auth["tenant"], arguments["knowledge_base_id"])
            docs = [dict(row) for row in db.execute("SELECT id,filename,content FROM documents WHERE tenant_id=? AND knowledge_base_id=? AND status='indexed'", (auth["tenant"], arguments["knowledge_base_id"])).fetchall()]
            hits = search(arguments["query"], docs, int(arguments.get("limit", 5)))
            result = {"answer": answer(arguments["query"], hits), "citations": hits}
        else:
            raise RuntimeError("Tool transport is not available")
    except Exception as error:
        db.execute("UPDATE tool_executions SET status='failed',error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], approval["execution_id"]))
        audit(db, auth, "tool.approval.execution_failed", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
        db.commit()
        raise HTTPException(502, "Approved tool execution failed") from error
    encoded = json.dumps(result, ensure_ascii=False, default=str)
    db.execute("UPDATE tool_executions SET status='completed',result_json=?,duration_ms=0,completed_at=CURRENT_TIMESTAMP WHERE id=?", (encoded, approval["execution_id"]))
    audit(db, auth, "tool.approval.approved", "tool_execution", approval["execution_id"], {"approval_id": approval_id})
    db.commit()
    return {"approval_id": approval_id, "status": "approved", "result": result}


@app.get("/api/feishu/user-mappings")
def list_feishu_user_mappings(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute("SELECT m.id,m.open_id,m.user_id,u.email,u.display_name,m.default_knowledge_base_id,m.enabled,m.created_at FROM feishu_user_mappings m JOIN users u ON u.id=m.user_id AND u.tenant_id=m.tenant_id WHERE m.tenant_id=? ORDER BY m.created_at DESC", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/feishu/user-mappings", status_code=201)
def upsert_feishu_user_mapping(body: FeishuUserMappingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    user = db.execute("SELECT id FROM users WHERE id=? AND tenant_id=?", (body.user_id, auth["tenant"])).fetchone()
    if not user:
        raise HTTPException(404, "User not found in this tenant")
    if body.default_knowledge_base_id:
        owned_kb(db, auth["tenant"], body.default_knowledge_base_id)
    mapping_id = str(uuid.uuid4())
    db.execute("INSERT INTO feishu_user_mappings(id,tenant_id,user_id,open_id,default_knowledge_base_id) VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,open_id) DO UPDATE SET user_id=excluded.user_id,default_knowledge_base_id=excluded.default_knowledge_base_id,enabled=TRUE", (mapping_id, auth["tenant"], body.user_id, body.open_id, body.default_knowledge_base_id))
    row = db.execute("SELECT id FROM feishu_user_mappings WHERE tenant_id=? AND open_id=?", (auth["tenant"], body.open_id)).fetchone()
    audit(db, auth, "feishu.identity.map", "feishu_user_mapping", row["id"], {"open_id": body.open_id, "user_id": body.user_id})
    db.commit()
    return {"id": row["id"], "open_id": body.open_id, "user_id": body.user_id, "default_knowledge_base_id": body.default_knowledge_base_id, "enabled": True}


@app.delete("/api/feishu/user-mappings/{open_id}", status_code=204)
def delete_feishu_user_mapping(open_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute("SELECT id FROM feishu_user_mappings WHERE tenant_id=? AND open_id=?", (auth["tenant"], open_id)).fetchone()
    if not row:
        raise HTTPException(404, "Mapping not found")
    db.execute("DELETE FROM feishu_user_mappings WHERE id=?", (row["id"],))
    audit(db, auth, "feishu.identity.unmap", "feishu_user_mapping", row["id"], {"open_id": open_id})
    db.commit()


@app.get("/api/feishu/chat-bindings")
def list_feishu_chat_bindings(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    rows = db.execute("SELECT c.id,c.chat_id,c.knowledge_base_id,k.name AS knowledge_base_name,c.enabled,c.created_at FROM feishu_chat_bindings c JOIN knowledge_bases k ON k.id=c.knowledge_base_id AND k.tenant_id=c.tenant_id WHERE c.tenant_id=? ORDER BY c.created_at DESC", (auth["tenant"],)).fetchall()
    return [dict(row) for row in rows]


@app.post("/api/feishu/chat-bindings", status_code=201)
def upsert_feishu_chat_binding(body: FeishuChatBindingRequest, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    owned_kb(db, auth["tenant"], body.knowledge_base_id)
    binding_id = str(uuid.uuid4())
    db.execute("INSERT INTO feishu_chat_bindings(id,tenant_id,chat_id,knowledge_base_id,enabled) VALUES(?,?,?,?,?) ON CONFLICT(tenant_id,chat_id) DO UPDATE SET knowledge_base_id=excluded.knowledge_base_id,enabled=excluded.enabled", (binding_id, auth["tenant"], body.chat_id, body.knowledge_base_id, body.enabled))
    row = db.execute("SELECT id FROM feishu_chat_bindings WHERE tenant_id=? AND chat_id=?", (auth["tenant"], body.chat_id)).fetchone()
    audit(db, auth, "feishu.chat.bind", "feishu_chat_binding", row["id"], {"chat_id": body.chat_id, "knowledge_base_id": body.knowledge_base_id, "enabled": body.enabled})
    db.commit()
    return {"id": row["id"], "chat_id": body.chat_id, "knowledge_base_id": body.knowledge_base_id, "enabled": body.enabled}


@app.delete("/api/feishu/chat-bindings/{chat_id}", status_code=204)
def delete_feishu_chat_binding(chat_id: str, auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    row = db.execute("SELECT id FROM feishu_chat_bindings WHERE tenant_id=? AND chat_id=?", (auth["tenant"], chat_id)).fetchone()
    if not row:
        raise HTTPException(404, "Binding not found")
    db.execute("DELETE FROM feishu_chat_bindings WHERE id=?", (row["id"],))
    audit(db, auth, "feishu.chat.unbind", "feishu_chat_binding", row["id"], {"chat_id": chat_id})
    db.commit()


def load_bound_tools(db, tenant_id: str, agent_id: str) -> list[dict]:
    """The tools bound to an Agent, in the shape the selector expects."""
    rows = db.execute(
        "SELECT t.id,t.name,t.version,t.description,t.input_schema_json,t.risk_level,t.transport,t.remote_name,"
        "t.server_id,b.requires_approval,s.endpoint_url FROM agent_tool_bindings b "
        "JOIN tool_definitions t ON t.id=b.tool_id AND t.tenant_id=b.tenant_id "
        "LEFT JOIN mcp_servers s ON s.id=t.server_id "
        "WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.enabled=TRUE ORDER BY t.name",
        (agent_id, tenant_id),
    ).fetchall()
    return [
        {
            "id": row["id"], "name": row["name"], "version": row["version"],
            "description": row["description"], "input_schema": json.loads(row["input_schema_json"]),
            "risk_level": row["risk_level"], "transport": row["transport"],
            "remote_name": row["remote_name"], "server_id": row["server_id"],
            "endpoint_url": row["endpoint_url"], "requires_approval": bool(row["requires_approval"]),
            "enabled": True,
        }
        for row in rows
    ]


async def execute_agent_run(kb_id: str, body: QueryRequest, auth, db, existing_run_id: str | None = None, queue_only: bool = False):
    owned_kb(db, auth["tenant"], kb_id)
    existing = None
    if existing_run_id:
        existing = db.execute(
            "SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id=?",
            (existing_run_id, auth["tenant"], auth["sub"], kb_id),
        ).fetchone()
        if not existing:
            raise HTTPException(404, "Agent run not found")
        if existing["status"] == RunState.COMPLETED.value:
            return {"run_id": existing_run_id, "status": existing["status"], "answer": existing["answer"], "reused": True}
        if existing["status"] == "waiting_approval":
            raise HTTPException(409, "Run is awaiting an approval decision")
        body = QueryRequest(question=existing["question"], conversation_id=existing["conversation_id"], agent_id=existing["agent_id"])
    if body.agent_id:
        agent_row = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (body.agent_id, auth["tenant"])).fetchone()
    else:
        agent_row = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
    if not agent_row:
        raise HTTPException(404, "Agent not found")
    agent_id = agent_row["id"]
    bound_tools = load_bound_tools(db, auth["tenant"], agent_id)
    if not bound_tools:
        raise HTTPException(403, "Agent does not have any enabled tool bound")
    conversation_id = body.conversation_id or str(uuid.uuid4())
    if body.conversation_id:
        conversation = db.execute(
            "SELECT id FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=? AND knowledge_base_id=?",
            (conversation_id, auth["tenant"], auth["sub"], kb_id),
        ).fetchone()
        if not conversation:
            raise HTTPException(404, "Conversation not found")
    else:
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
            (conversation_id, auth["tenant"], auth["sub"], kb_id, body.question[:120]),
        )
    run_id = existing_run_id or str(uuid.uuid4())
    if not existing:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,question,status) VALUES(?,?,?,?,?,?,?,?)",
            (run_id, auth["tenant"], auth["sub"], agent_id, kb_id, conversation_id, body.question, "queued" if queue_only else "running"),
        )
        db.execute(
            "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,sequence_no) "
            "VALUES(?,?,?,?,'user',?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
            (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, body.question, conversation_id),
        )
    else:
        db.execute("UPDATE agent_runs SET status='running',error='',updated_at=CURRENT_TIMESTAMP WHERE id=?", (run_id,))
    db.execute("UPDATE agent_conversations SET updated_at=CURRENT_TIMESTAMP WHERE id=?", (conversation_id,))
    db.commit()
    if queue_only:
        return {"run_id": run_id, "conversation_id": conversation_id, "status": "queued"}
    docs = [dict(row) for row in db.execute(
        "SELECT id,filename,content FROM documents WHERE knowledge_base_id=? AND tenant_id=? AND status='indexed'",
        (kb_id, auth["tenant"]),
    ).fetchall()]
    checkpoint = load_checkpoint(db, auth["tenant"], run_id, "planner:0")
    if checkpoint:
        body = QueryRequest(question=body.question, conversation_id=conversation_id, agent_id=agent_id, limit=int(checkpoint.get("limit", 5)))
        plan = Plan(steps=[PlanStep(**item) for item in checkpoint["steps"]], question=checkpoint["question"])
    else:
        plan = build_plan(body.question, bound_tools)
        save_checkpoint(db, auth["tenant"], run_id, "planner:0", "PLANNER", {
            "question": body.question, "limit": body.limit, "steps": [step.__dict__ for step in plan.steps],
        })
    if not plan.steps:
        raise HTTPException(403, "No enabled tool is available for this Agent")
    secret = os.getenv("IPX_INTERNAL_HMAC_SECRET", "")
    identity = {"tenant_id": auth["tenant"], "user_id": auth["sub"], "agent_id": agent_id}
    mcp_endpoint = os.getenv("IPX_MCP_SERVER_URL", "").strip()

    def builtin_handler(tool_name: str, tool_arguments: dict):
        """The builtin knowledge search, optionally through the platform MCP server."""
        if tool_name != "knowledge_search":
            raise RuntimeError(f"Tool {tool_name} has no builtin implementation")
        if mcp_endpoint:
            if not secret:
                raise RuntimeError("IPX_INTERNAL_HMAC_SECRET is required when MCP is enabled")
            payload = call_ipx_tool(mcp_endpoint, auth["tenant"], auth["sub"], agent_id, secret, "knowledge_search", {
                "agent_id": agent_id, "knowledge_base_id": kb_id,
                "query": tool_arguments.get("question") or body.question, "limit": body.limit,
            })
            return {"answer": payload["answer"], "citations": payload["citations"]}
        hits = search(body.question, docs, body.limit)
        return {"answer": answer(body.question, hits), "citations": hits}

    executor = durable_executor(db, auth["tenant"], run_id, make_executor(db, auth["tenant"], identity, secret, run_id, builtin_handler))
    try:
        outcomes = await execute_plan(plan, executor)
    except Exception as error:
        db.execute("UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (RunState.FAILED.value, str(error)[:1000], run_id))
        db.commit()
        raise HTTPException(500, "Agent run failed") from error

    # Persist the plan and its outcomes.
    for index, (step, outcome) in enumerate(zip(plan.steps, outcomes), start=1):
        db.execute(
            "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json,error,created_at,completed_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP) "
            "ON CONFLICT(run_id,step_index) DO UPDATE SET status=excluded.status,result_json=excluded.result_json,error=excluded.error,completed_at=CURRENT_TIMESTAMP",
            (str(uuid.uuid4()), auth["tenant"], run_id, index, step.tool, outcome.status,
             json.dumps({k: v for k, v in step.arguments.items() if not k.startswith("__")}, ensure_ascii=False, default=str),
             json.dumps(outcome.result, ensure_ascii=False, default=str) if outcome.result is not None else "{}",
             outcome.error),
        )

    completed = [outcome for outcome in outcomes if outcome.status == "completed"]
    waiting = [outcome for outcome in outcomes if outcome.status == "waiting_approval"]
    failed = [outcome for outcome in outcomes if outcome.status == "failed"]
    final_result = completed[-1].result if completed else None
    answer_text = result_to_answer(final_result) if final_result is not None else ""
    citations = result_to_citations(final_result) if final_result is not None else []

    if failed and not completed:
        db.execute("UPDATE agent_runs SET status=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (RunState.FAILED.value, failed[0].error, run_id))
        db.commit()
        raise HTTPException(502, f"Tool execution failed: {failed[0].error}") from None

    status = RunState.COMPLETED.value
    if waiting:
        # The run pauses on the approval gate instead of failing.
        status = "waiting_approval"
    db.execute("DELETE FROM agent_messages WHERE run_id=? AND role='assistant'", (run_id,))
    db.execute(
        "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
        "VALUES(?,?,?,?,'assistant',?,?,COALESCE((SELECT MAX(sequence_no)+1 FROM agent_messages WHERE conversation_id=?),1))",
        (str(uuid.uuid4()), auth["tenant"], conversation_id, run_id, answer_text or summarize(outcomes),
         json.dumps(citations, ensure_ascii=False, default=str), conversation_id),
    )
    db.execute("UPDATE agent_runs SET status=?,answer=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (status, answer_text, run_id))
    audit(db, auth, "agent.run.completed", "agent_run", run_id,
          {"knowledge_base_id": kb_id, "conversation_id": conversation_id, "steps": len(plan.steps)})
    db.commit()
    return {
        "run_id": run_id, "conversation_id": conversation_id, "status": status,
        "question": body.question, "answer": answer_text, "citations": citations,
        "plan": plan.to_dict(),
        "steps": [outcome.to_dict() for outcome in outcomes],
        "summary": summarize(outcomes),
        "mode": "orchestrated",
    }


@app.post("/api/knowledge-bases/{kb_id}/agent")
async def run_agent(kb_id: str, body: QueryRequest, auth=Depends(current_user), db=Depends(get_db)):
    return await execute_agent_run(kb_id, body, auth, db)


@app.post("/api/agent/runs", status_code=201)
async def create_agent_run(body: AgentRunRequest, auth=Depends(current_user), db=Depends(get_db)):
    query = QueryRequest(question=body.question, limit=body.limit, conversation_id=body.conversation_id, agent_id=body.agent_id)
    temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
    if not temporal_address:
        return await execute_agent_run(body.knowledge_base_id, query, auth, db)
    queued = await execute_agent_run(body.knowledge_base_id, query, auth, db, queue_only=True)
    try:
        from temporalio.client import Client
        from services.approval_workflow.agent_workflow import AgentRunWorkflow
        client = await Client.connect(temporal_address)
        await client.start_workflow(
            AgentRunWorkflow.run,
            args=[queued["run_id"], auth["tenant"], auth["sub"], body.knowledge_base_id],
            id=f"ipx-agent-{queued['run_id']}", task_queue=os.getenv("IPX_AGENT_TASK_QUEUE", "ipx-agent-runs"),
        )
    except Exception as error:
        db.execute("UPDATE agent_runs SET status='dispatch_failed',error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], queued["run_id"]))
        db.commit()
        raise HTTPException(503, "Agent workflow dispatch failed; run can be resumed by ID") from error
    return queued


@app.post("/api/agent/runs/{run_id}/resume")
async def resume_agent_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT knowledge_base_id,question,agent_id,status FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?", (run_id, auth["tenant"], auth["sub"])).fetchone()
    if not row:
        raise HTTPException(404, "Agent run not found")
    if row["status"] == "waiting_approval":
        raise HTTPException(409, "Run is awaiting an approval decision")
    return await execute_agent_run(row["knowledge_base_id"], QueryRequest(question=row["question"], agent_id=row["agent_id"]), auth, db, run_id)


@app.get("/api/agent/runs/{run_id}")
def get_agent_run(run_id: str, auth=Depends(current_user), db=Depends(get_db)):
    run = db.execute("SELECT * FROM agent_runs WHERE id=? AND tenant_id=? AND user_id=?", (run_id, auth["tenant"], auth["sub"])).fetchone()
    if not run:
        raise HTTPException(404, "Agent run not found")
    steps = db.execute("SELECT step_index,tool_name,status,arguments_json,result_json,error,created_at,completed_at FROM agent_run_steps WHERE run_id=? ORDER BY step_index", (run_id,)).fetchall()
    return {**dict(run), "steps": [{**dict(step), "arguments": json.loads(step["arguments_json"]), "result": json.loads(step["result_json"])} for step in steps]}


@app.get("/api/agent/conversations/{conversation_id}")
def get_agent_conversation(conversation_id: str, auth=Depends(current_user), db=Depends(get_db)):
    conversation = db.execute("SELECT id,knowledge_base_id,title,created_at,updated_at FROM agent_conversations WHERE id=? AND tenant_id=? AND user_id=?", (conversation_id, auth["tenant"], auth["sub"])).fetchone()
    if not conversation:
        raise HTTPException(404, "Conversation not found")
    messages = db.execute("SELECT id,run_id,role,content,citations_json,created_at FROM agent_messages WHERE conversation_id=? ORDER BY sequence_no", (conversation_id,)).fetchall()
    return {**dict(conversation), "messages": [{**dict(message), "citations": json.loads(message["citations_json"])} for message in messages]}


MCP_PROTOCOL_VERSIONS = {"2025-11-25", "2025-06-18", "2025-03-26"}


@app.post("/api/mcp")
async def mcp_endpoint(request: Request, auth=Depends(current_user), db=Depends(get_db)):
    origin = request.headers.get("origin")
    allowed_origins = {origin.strip() for origin in os.getenv("IPX_MCP_ALLOWED_ORIGINS", "http://localhost:8000").split(",") if origin.strip()}
    if origin and origin not in allowed_origins:
        raise HTTPException(403, "MCP Origin is not allowed")
    accepted = {value.strip().split(";", 1)[0].lower() for value in request.headers.get("accept", "").split(",") if value.strip()}
    if not {"application/json", "text/event-stream"}.issubset(accepted):
        raise HTTPException(406, "MCP clients must accept application/json and text/event-stream")
    protocol = request.headers.get("mcp-protocol-version", "2025-03-26")
    if protocol not in MCP_PROTOCOL_VERSIONS:
        raise HTTPException(400, "Unsupported MCP protocol version")
    message = await request.json()
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return JSONResponse({"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None,
                             "error": {"code": -32600, "message": "Invalid JSON-RPC request"}})
    method, request_id = message["method"], message.get("id")
    if method.startswith("notifications/") and request_id is None:
        return Response(status_code=202)
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "params must be an object"}})
    if method == "initialize":
        requested = params.get("protocolVersion", protocol)
        if requested not in MCP_PROTOCOL_VERSIONS:
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Unsupported MCP protocol version"}})
        result = {"protocolVersion": requested, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "ipx-agent-runtime", "version": app.version}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        agent_id = params.get("agent_id")
        if agent_id:
            agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (agent_id, auth["tenant"])).fetchone()
        else:
            agent = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
        if not agent:
            result = {"tools": []}
        else:
            bindings = db.execute("SELECT t.name,t.description,t.input_schema_json,t.risk_level,b.requires_approval FROM agent_tool_bindings b JOIN tool_definitions t ON t.id=b.tool_id WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.enabled=TRUE ORDER BY t.name", (agent["id"], auth["tenant"])).fetchall()
            result = {"tools": [{"name": row["name"], "description": row["description"], "inputSchema": json.loads(row["input_schema_json"]), "annotations": {"readOnlyHint": not needs_approval(row["risk_level"], bool(row["requires_approval"])), "destructiveHint": needs_approval(row["risk_level"], bool(row["requires_approval"]))}} for row in bindings]}
    elif method == "tools/call":
        tool_name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(tool_name, str) or not isinstance(arguments, dict):
            return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Unknown tool or invalid arguments"}})
        agent_id = params.get("agent_id")
        if agent_id:
            agent = db.execute("SELECT id FROM agent_definitions WHERE id=? AND tenant_id=? AND status='active'", (agent_id, auth["tenant"])).fetchone()
        else:
            agent = db.execute("SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant' AND status='active'", (auth["tenant"],)).fetchone()
        tool_row = None
        if agent:
            tool_row = db.execute("SELECT t.*,b.requires_approval,s.endpoint_url,s.auth_env,s.protocol_version FROM agent_tool_bindings b JOIN tool_definitions t ON t.id=b.tool_id LEFT JOIN mcp_servers s ON s.id=t.server_id WHERE b.agent_id=? AND b.tenant_id=? AND b.enabled=TRUE AND t.name=? AND t.enabled=TRUE", (agent["id"], auth["tenant"], tool_name)).fetchone()
        if not tool_row:
            result = {"content": [{"type": "text", "text": "Tool is not available to this Agent"}], "isError": True}
        else:
            registry = ToolRegistry()
            registry.register(tool_name, tool_row["description"], lambda **_: None, json.loads(tool_row["input_schema_json"]))
            try:
                registry.invoke(tool_name, arguments)
            except (ValueError, KeyError) as error:
                return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": str(error)}})
            execution_id = str(uuid.uuid4())
            approval_required = needs_approval(tool_row["risk_level"], bool(tool_row["requires_approval"]))
            db.execute("INSERT INTO tool_executions(id,tenant_id,agent_id,tool_id,requested_by,tool_name,status,arguments_json) VALUES(?,?,?,?,?,?,?,?)", (execution_id, auth["tenant"], agent["id"], tool_row["id"], auth["sub"], tool_name, "waiting_approval" if approval_required else "running", json.dumps(arguments, ensure_ascii=False)))
            if approval_required:
                approver_user_id = params.get("approver_user_id")
                approver = db.execute(
                    "SELECT 1 FROM users u JOIN user_roles ur ON ur.user_id=u.id JOIN roles r ON r.id=ur.role_id "
                    "WHERE u.id=? AND u.tenant_id=? AND r.tenant_id=? AND r.name='admin'",
                    (approver_user_id, auth["tenant"], auth["tenant"]),
                ).fetchone()
                if not approver or approver_user_id == auth["sub"]:
                    db.rollback()
                    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "A different tenant administrator must be selected as approver"}})
                approval_id = str(uuid.uuid4())
                expires_at = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
                digest = snapshot_digest(auth["tenant"], auth["sub"], agent["id"], tool_row["id"], tool_name, arguments)
                db.execute("INSERT INTO tool_approvals(id,tenant_id,execution_id,requested_by,approver_user_id,expires_at,arguments_sha256) VALUES(?,?,?,?,?,?,?)", (approval_id, auth["tenant"], execution_id, auth["sub"], approver_user_id, expires_at, digest))
                temporal_address = os.getenv("IPX_TEMPORAL_ADDRESS", "").strip()
                if temporal_address:
                    try:
                        from temporalio.client import Client
                        from services.approval_workflow.workflow import ApprovalWorkflow, ApprovalRequest
                        client = await Client.connect(temporal_address)
                        await client.start_workflow(
                            ApprovalWorkflow.run,
                            ApprovalRequest(approval_id, auth["tenant"], execution_id, digest, 600),
                            id=f"ipx-approval-{approval_id}",
                            task_queue=os.getenv("IPX_TEMPORAL_TASK_QUEUE", "ipx-approvals"),
                        )
                    except Exception:
                        db.rollback()
                        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": "Approval workflow is unavailable; no tool was queued"}})
                audit(db, auth, "tool.approval.requested", "tool_execution", execution_id, {"approval_id": approval_id, "tool": tool_name})
                db.commit()
                result = {"content": [{"type": "text", "text": f"Approval required. Approval ID: {approval_id}"}], "structuredContent": {"approval_required": True, "approval_id": approval_id}, "isError": False}
            else:
                started = time.monotonic()
                try:
                    if tool_row["transport"] == "builtin" and tool_name == "knowledge_search":
                        kb_id = arguments["knowledge_base_id"]
                        owned_kb(db, auth["tenant"], kb_id)
                        query = arguments["query"]
                        limit = int(arguments.get("limit", 5))
                        rows = db.execute("SELECT id,filename,content FROM documents WHERE knowledge_base_id=? AND tenant_id=? AND status='indexed'", (kb_id, auth["tenant"])).fetchall()
                        hits = search(query, [dict(row) for row in rows], limit)
                        payload = {"question": query, "answer": answer(query, hits), "citations": hits}
                    elif tool_row["transport"] == "mcp":
                        validate_server_url(tool_row["endpoint_url"])
                        payload = await call_remote_tool(tool_row["endpoint_url"], tool_row["remote_name"], arguments, tool_row["auth_env"], tool_row["protocol_version"])
                    else:
                        raise RuntimeError("Tool transport is unavailable")
                    duration_ms = int((time.monotonic() - started) * 1000)
                    encoded = json.dumps(payload, ensure_ascii=False, default=str)
                    db.execute("UPDATE tool_executions SET status='completed',result_json=?,duration_ms=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (encoded, duration_ms, execution_id))
                    audit(db, auth, "tool.execution.completed", "tool_execution", execution_id, {"tool": tool_name, "duration_ms": duration_ms})
                    db.commit()
                    result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, default=str)}], "structuredContent": payload, "isError": False}
                except Exception as error:
                    duration_ms = int((time.monotonic() - started) * 1000)
                    db.execute("UPDATE tool_executions SET status='failed',error=?,duration_ms=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (str(error)[:1000], duration_ms, execution_id))
                    audit(db, auth, "tool.execution.failed", "tool_execution", execution_id, {"tool": tool_name})
                    db.commit()
                    result = {"content": [{"type": "text", "text": "Tool execution failed"}], "isError": True}
    else:
        return JSONResponse({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "Method not found"}})
    if request_id is None:
        return Response(status_code=202)
    return JSONResponse({"jsonrpc": "2.0", "id": request_id, "result": result}, headers={"MCP-Protocol-Version": protocol})


@app.get("/api/mcp")
def mcp_get_not_supported(auth=Depends(current_user)):
    return Response(status_code=405, headers={"Allow": "POST"})


STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))
