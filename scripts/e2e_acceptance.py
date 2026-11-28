#!/usr/bin/env python3
"""End-to-end acceptance for the IPX platform chain.

    Feishu message -> feishu connector -> queue -> worker -> Agent run
                   -> high-risk tool -> two-person approval -> reply

The run touches the live Compose stack but creates its own tenant and removes it
afterwards. Feishu traffic is redirected to ``scripts/feishu_stub.py`` by the
``FEISHU_API_BASE_URL`` override, so no real message is ever sent.

Prerequisites:
    python3 scripts/feishu_stub.py --port 8899 &
    FEISHU_API_BASE_URL=http://host.docker.internal:8899 for feishu-worker

Exit status is 0 only when every step passed.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from psycopg.rows import dict_row

API = os.getenv("IPX_E2E_API", "http://localhost:18000").rstrip("/")
CONNECTOR = os.getenv("IPX_E2E_CONNECTOR", "http://localhost:8085").rstrip("/")
STUB = os.getenv("IPX_E2E_STUB", "http://localhost:8899").rstrip("/")
DB_URL = os.getenv(
    "IPX_E2E_DATABASE_URL",
    "postgresql://ipx_app:change-this-local-password@localhost:55432/ipx",
)
ROOT = Path(__file__).resolve().parents[1]

RESULT_DOC = "差旅报销标准：一线城市每晚上限 600 元，其他城市每晚上限 400 元。"
QUESTION = "一线城市差旅报销每晚上限是多少？"
RESULTS: list[tuple[str, bool, str]] = []
_ACTIVE_TENANT: str | None = None
_CLEANED = False


def step(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' — ' + detail) if detail else ''}", flush=True)


def fail(name: str, detail: str) -> None:
    step(name, False, detail)
    raise SystemExit(1)


def env_file() -> dict[str, str]:
    values: dict[str, str] = {}
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _publish_event(open_id: str, chat_id: str, question: str, verify_token: str, encrypt_key: str) -> tuple[bool, str]:
    """Encrypt and sign one ``im.message.receive_v1`` event for the connector."""
    event = {
        "schema": "2.0",
        "header": {
            "event_id": f"evt-{uuid.uuid4().hex}",
            "event_type": "im.message.receive_v1",
            "tenant_key": "e2e",
            "token": verify_token,
            "create_time": str(int(time.time() * 1000)),
        },
        "event": {
            "sender": {"sender_id": {"open_id": open_id}, "sender_type": "user"},
            "message": {
                "message_id": f"om_e2e_{uuid.uuid4().hex[:10]}",
                "chat_id": chat_id,
                "chat_type": "p2p",
                "message_type": "text",
                "content": json.dumps({"text": question}, ensure_ascii=False),
            },
        },
    }
    plaintext = json.dumps(event, ensure_ascii=False).encode()
    key = hashlib.sha256(encrypt_key.encode()).digest()
    iv = os.urandom(16)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()
    envelope = json.dumps({"encrypt": base64.b64encode(iv + ciphertext).decode()})

    timestamp, nonce = str(int(time.time())), secrets.token_hex(8)
    signature = hashlib.sha256(f"{timestamp}{nonce}{encrypt_key}{envelope}".encode()).hexdigest()
    response = httpx.post(
        f"{CONNECTOR}/webhooks/feishu/events",
        content=envelope.encode(),
        headers={
            "Content-Type": "application/json",
            "X-Lark-Request-Timestamp": timestamp,
            "X-Lark-Request-Nonce": nonce,
            "X-Lark-Signature": signature,
        },
        timeout=20,
    )
    return response.status_code == 200, f"{response.status_code} {response.text[:160]}"


def _replies() -> list[str]:
    """Text bodies the worker sent with the reply API (cards are excluded)."""
    requests = httpx.get(f"{STUB}/__requests", timeout=10).json().get("requests", [])
    texts: list[str] = []
    for item in requests:
        if "/im/v1/messages/" not in item["path"]:
            continue
        try:
            texts.append(str(json.loads(item["body"].get("content", "{}")).get("text", "")))
        except (json.JSONDecodeError, AttributeError):
            texts.append(str(item["body"])[:200])
    return texts


def _wait_for_reply(min_count: int, needle: str, timeout: float = 120.0) -> tuple[bool, str]:
    deadline, last = time.time() + timeout, ""
    while time.time() < deadline:
        texts = _replies()
        if len(texts) >= min_count:
            last = texts[-1]
            if needle in last:
                return True, last[:220]
        time.sleep(3)
    return False, last[:220]


class Db:
    """Short-lived PostgreSQL connection with the tenant context applied."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id

    def __enter__(self):
        self.conn = psycopg.connect(DB_URL, row_factory=dict_row)
        self.conn.execute("SELECT set_config('app.tenant_id', %s, false)", (self.tenant_id,))
        self.conn.commit()
        return self.conn

    def __exit__(self, *exc):
        self.conn.close()


def password_hash(password: str) -> str:
    """BCrypt cost 12, the format the identity service's encoder produces.

    The platform has no invite API yet, so this harness is the only place
    outside the identity service that writes a credential hash.
    """
    import bcrypt

    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def register(client: httpx.Client) -> dict:
    email = f"e2e-{uuid.uuid4().hex[:10]}@example.test"
    response = client.post("/api/auth/register", json={
        "tenant_name": f"E2E {uuid.uuid4().hex[:6]}",
        "name": "E2E Owner",
        "email": email,
        "password": secrets.token_urlsafe(18),
    })
    if response.status_code != 201:
        fail("register tenant", f"{response.status_code} {response.text[:300]}")
    body = response.json()
    body["email"] = email
    return body


def add_second_admin(tenant_id: str, slug: str, client: httpx.Client) -> dict:
    """The platform has no invite API; the approver is seeded directly."""
    email = f"e2e-approver-{uuid.uuid4().hex[:8]}@example.test"
    password = secrets.token_urlsafe(18)
    user_id = str(uuid.uuid4())
    with Db(tenant_id) as conn:
        role = conn.execute("SELECT id FROM roles WHERE tenant_id=%s AND name='admin'", (tenant_id,)).fetchone()
        conn.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(%s,%s,%s,%s,%s)",
            (user_id, tenant_id, email, "E2E Approver", password_hash(password)),
        )
        conn.execute(
            "INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(%s,%s,%s)",
            (tenant_id, user_id, role["id"]),
        )
        conn.commit()
    response = client.post("/api/auth/login", json={"email": email, "password": password, "tenant_slug": slug})
    if response.status_code != 200:
        fail("approver login", f"{response.status_code} {response.text[:300]}")
    return {"user_id": user_id, "email": email, "token": response.json()["access_token"]}


def main() -> int:
    env = env_file()
    app_id = env.get("FEISHU_APP_ID", "")
    verify_token = env.get("FEISHU_VERIFICATION_TOKEN") or env.get("FEISHU_VERIFY_TOKEN", "")
    encrypt_key = env.get("FEISHU_ENCRYPT_KEY", "")
    if not (app_id and verify_token and encrypt_key):
        fail(
            "read Feishu credentials",
            "FEISHU_APP_ID / FEISHU_VERIFICATION_TOKEN / FEISHU_ENCRYPT_KEY missing from .env",
        )

    client = httpx.Client(base_url=API, timeout=60.0)
    admin = httpx.Client(base_url=API, timeout=60.0)

    health = client.get("/api/health")
    step("api health", health.status_code == 200 and health.json().get("status") == "ok")

    account = register(client)
    tenant_id, slug, owner_token = account["user"]["tenant_id"], account["tenant_slug"], account["access_token"]
    global _ACTIVE_TENANT
    _ACTIVE_TENANT = tenant_id
    client.headers["Authorization"] = f"Bearer {owner_token}"
    step("register tenant", True, f"tenant={tenant_id}")

    approver = add_second_admin(tenant_id, slug, admin)
    admin.headers["Authorization"] = f"Bearer {approver['token']}"
    step("second administrator", True, approver["email"])

    kb = client.post("/api/knowledge-bases", json={"name": "E2E Travel Policy", "description": "acceptance"})
    if kb.status_code != 201:
        fail("create knowledge base", f"{kb.status_code} {kb.text[:300]}")
    kb_id = kb.json()["id"]
    step("create knowledge base", True, kb_id)

    doc_id = str(uuid.uuid4())
    with Db(tenant_id) as conn:
        conn.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
            "version,status,checksum,object_key,created_by) "
            "VALUES(%s,%s,%s,'policy.txt','text/plain',%s,%s,1,'indexed',%s,%s,%s)",
            (doc_id, tenant_id, kb_id, RESULT_DOC, len(RESULT_DOC.encode()),
             hashlib.sha256(RESULT_DOC.encode()).hexdigest(),
             f"{tenant_id}/{kb_id}/{doc_id}/v1/policy.txt", account["user"]["id"]),
        )
        conn.commit()
    step("seed document", True, doc_id)

    run = client.post(f"/api/knowledge-bases/{kb_id}/agent", json={"question": QUESTION, "limit": 5})
    if run.status_code != 200:
        fail("agent run", f"{run.status_code} {run.text[:400]}")
    answer = str(run.json().get("answer") or "")
    step("agent answers from documents", "600" in answer, answer[:120])

    with Db(tenant_id) as conn:
        conn.execute(
            "UPDATE tool_definitions SET risk_level='HIGH' WHERE tenant_id=%s AND name='knowledge_search'",
            (tenant_id,),
        )
        conn.execute(
            "UPDATE agent_tool_bindings SET requires_approval=TRUE WHERE tenant_id=%s", (tenant_id,)
        )
        conn.commit()

    mcp_headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2025-03-26",
        "Content-Type": "application/json",
    }
    call = client.post("/api/mcp", headers=mcp_headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {
            "name": "knowledge_search",
            "arguments": {"knowledge_base_id": kb_id, "query": QUESTION, "limit": 5},
            "approver_user_id": approver["user_id"],
        },
    })
    if call.status_code != 200:
        fail("mcp tools/call", f"{call.status_code} {call.text[:400]}")
    structured = (call.json().get("result") or {}).get("structuredContent") or {}
    approval_id = structured.get("approval_id")
    step("high-risk tool demands approval", bool(approval_id), str(approval_id))

    self_approval = client.post(f"/api/tool-approvals/{approval_id}/decision", json={"decision": "approved"})
    step("requester cannot approve own request", self_approval.status_code == 403,
         f"{self_approval.status_code} {self_approval.text[:120]}")

    decision = admin.post(f"/api/tool-approvals/{approval_id}/decision",
                          json={"decision": "approved", "reason": "e2e"})
    step("assigned approver approves", decision.status_code == 200,
         f"{decision.status_code} {decision.text[:160]}")

    completed, payload = False, ""
    deadline = time.time() + 90
    while time.time() < deadline:
        executions = admin.get("/api/tool-executions", params={"limit": 20})
        if executions.status_code == 200:
            for item in executions.json():
                if item.get("tool_name") != "knowledge_search":
                    continue
                if item.get("status") == "completed":
                    completed, payload = True, json.dumps(item.get("result"), ensure_ascii=False)[:200]
                    break
        if completed:
            break
        time.sleep(3)
    step("approved tool executed", completed, payload)

    # Back to the default risk so the chat path stays usable; the pause below is
    # asserted separately.
    with Db(tenant_id) as conn:
        conn.execute(
            "UPDATE tool_definitions SET risk_level='LOW' WHERE tenant_id=%s AND name='knowledge_search'",
            (tenant_id,),
        )
        conn.execute(
            "UPDATE agent_tool_bindings SET requires_approval=FALSE WHERE tenant_id=%s", (tenant_id,)
        )
        conn.commit()

    mapping = client.post("/api/feishu/user-mappings", json={
        "open_id": f"ou_e2e_{uuid.uuid4().hex[:8]}",
        "user_id": account["user"]["id"],
        "default_knowledge_base_id": kb_id,
    })
    if mapping.status_code != 201:
        fail("map feishu identity", f"{mapping.status_code} {mapping.text[:300]}")
    open_id = mapping.json()["open_id"]
    step("map feishu identity", True, open_id)

    approver_mapping = client.post("/api/feishu/user-mappings", json={
        "open_id": f"ou_e2e_{uuid.uuid4().hex[:8]}",
        "user_id": approver["user_id"],
        "default_knowledge_base_id": kb_id,
    })
    approver_open_id = str(approver_mapping.json().get("open_id")) if approver_mapping.status_code == 201 else ""
    step("map approver feishu identity", bool(approver_open_id), approver_open_id)

    chat_id = f"oc_e2e_{uuid.uuid4().hex[:8]}"
    httpx.post(f"{STUB}/__reset", timeout=10)
    accepted, detail = _publish_event(open_id, chat_id, QUESTION, verify_token, encrypt_key)
    step("connector accepts signed event", accepted, detail)

    replied, reply_detail = _wait_for_reply(1, "600")
    step("worker replies through the Feishu API", replied, reply_detail)

    with Db(tenant_id) as conn:
        runs = conn.execute(
            "SELECT COUNT(*) AS n FROM agent_runs WHERE tenant_id=%s", (tenant_id,)
        ).fetchone()["n"]
        messages = conn.execute(
            "SELECT COUNT(*) AS n FROM agent_messages WHERE tenant_id=%s AND role='assistant'", (tenant_id,)
        ).fetchone()["n"]
    step("feishu message produced an agent run", runs >= 2 and messages >= 1, f"runs={runs} messages={messages}")

    # Raise the risk of the builtin tool: the chat run must pause, ask a human
    # and then continue by itself once the approval is decided.
    with Db(tenant_id) as conn:
        conn.execute(
            "UPDATE tool_definitions SET risk_level='HIGH' WHERE tenant_id=%s AND name='knowledge_search'",
            (tenant_id,),
        )
        conn.commit()

    before = len(_replies())
    accepted, detail = _publish_event(open_id, chat_id, QUESTION, verify_token, encrypt_key)
    step("high-risk event accepted", accepted, detail)

    asked, asked_detail = _wait_for_reply(before + 1, "审批")
    step("chat run asks a human for approval", asked, asked_detail)

    with Db(tenant_id) as conn:
        row = conn.execute(
            "SELECT approval_id FROM feishu_approval_origins WHERE tenant_id=%s "
            "ORDER BY created_at DESC LIMIT 1", (tenant_id,),
        ).fetchone()
    approval_id = str(row["approval_id"]) if row else ""
    step("paused chat run recorded an approval", bool(approval_id), approval_id)

    decision = admin.post(f"/api/tool-approvals/{approval_id}/decision",
                          json={"decision": "approved", "reason": "e2e chat"})
    step("approver approves the chat request", decision.status_code == 200,
         f"{decision.status_code} {decision.text[:140]}")

    answered, answered_detail = _wait_for_reply(before + 2, "600")
    step("chat receives the approved result", answered, answered_detail)

    cleanup(tenant_id)
    step("cleanup test tenant", True)

    failed = [name for name, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} acceptance steps passed")
    if failed:
        print("failed: " + ", ".join(failed))
        return 1
    return 0


def cleanup(tenant_id: str) -> None:
    """Remove the tenant the run created, retrying until foreign keys clear."""
    global _CLEANED
    _CLEANED = True
    with Db(tenant_id) as conn:
        rows = conn.execute(
            "SELECT c.relname AS table_name FROM pg_class c "
            "JOIN pg_attribute a ON a.attrelid = c.oid "
            "WHERE c.relkind = 'r' AND a.attname = 'tenant_id' AND a.attnum > 0 "
            "AND NOT a.attisdropped AND c.relname <> 'tenants'"
        ).fetchall()
        tables = [row["table_name"] for row in rows]
        for _ in range(len(tables) + 2):
            remaining = 0
            for table in tables:
                try:
                    conn.execute("SAVEPOINT cleanup_row")
                    conn.execute(f"DELETE FROM {table} WHERE tenant_id=%s", (tenant_id,))
                    conn.execute("RELEASE SAVEPOINT cleanup_row")
                except Exception:
                    conn.execute("ROLLBACK TO SAVEPOINT cleanup_row")
                    remaining += 1
            conn.commit()
            if not remaining:
                break
        conn.execute("DELETE FROM tenants WHERE id=%s", (tenant_id,))
        conn.commit()


if __name__ == "__main__":
    try:
        code = main()
    finally:
        if _ACTIVE_TENANT and not _CLEANED:
            cleanup(_ACTIVE_TENANT)
    raise SystemExit(code)
