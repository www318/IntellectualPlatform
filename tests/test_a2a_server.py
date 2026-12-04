"""A2A Server：真实 HTTP + 真实 PostgreSQL 上的协议端点验收。

覆盖顺序对应任务书：Card 发布、身份认证（正确 / 错误 / 过期 / 受众）、不受信任
Agent、未授权 Skill、任务创建 / 查询 / 取消、幂等、并发、SSE、Artifact、
Trust Revocation（含执行中撤销）、跨租户隔离、Agent Team 执行与 Run / Trace 关联。

协议请求全部打到真实的 uvicorn HTTP 服务，数据库是真实的 PostgreSQL。内部执行
入口在需要确定性的用例里被替换成一个会发出真实运行时事件、并真实写入
``agent_runs`` / ``execution_runs`` / ``run_events`` 的替身：协议链路、授权链路、
状态机与审计全部是真实实现，被替换的只有「模型回答」这一步。
"""
from __future__ import annotations

import json
import socket
import threading
import time
import uuid

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from conftest import register_account
from services.a2a.server import config, gateway, tasks
from services.api import database
from services.api.main import app

AUDIENCE = "https://ipx.example/a2a"
ISSUER = "https://b.example"
PUBLIC_BASE = "https://ipx.example"
SKILL_NAME = "a2a-enterprise-research"


# --------------------------------------------------------------------------- #
# 真实 HTTP 服务
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="session")
def live_server(_test_database):
    import uvicorn

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "A2A 测试服务未能启动"
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=15)


@pytest.fixture
def client(live_server):
    with httpx.Client(base_url=live_server, timeout=60) as http:
        yield http


@pytest.fixture(autouse=True)
def a2a_env(monkeypatch):
    monkeypatch.setenv("IPX_A2A_PUBLIC_BASE_URL", PUBLIC_BASE)
    monkeypatch.setenv("IPX_A2A_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("IPX_A2A_RECHECK_INTERVAL_SECONDS", "1")


# --------------------------------------------------------------------------- #
# 身份与夹具
# --------------------------------------------------------------------------- #

def partner_card(**overrides) -> dict:
    value = {
        "name": "Partner Research Agent",
        "description": "External research agent",
        "version": "1.2.0",
        "supportedInterfaces": [
            {"url": "https://partner.example/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "capabilities": {"streaming": True},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {"id": "partner-research", "name": "Partner Research",
             "description": "Research", "tags": ["research"]}
        ],
    }
    value.update(overrides)
    return value


@pytest.fixture(scope="module")
def signing():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    entry = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    entry["kid"] = "k1"
    return {
        "pem": key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
        "jwks": {"keys": [entry]},
    }


def token(signing, **claims) -> str:
    payload = {
        "iss": ISSUER, "sub": "svc-b", "aud": AUDIENCE,
        "iat": int(time.time()), "exp": int(time.time()) + 600, "jti": str(uuid.uuid4()),
        "scope": "a2a.invoke",
    }
    payload.update(claims)
    return jwt.encode(payload, signing["pem"], algorithm="RS256", headers={"kid": "k1"})


def admin_headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def protocol_headers(bearer: str, **overrides) -> dict:
    headers = {
        "Authorization": f"Bearer {bearer}",
        "A2A-Version": "1.0",
        "X-A2A-Nonce": str(uuid.uuid4()),
        "X-A2A-Timestamp": str(int(time.time())),
        "Idempotency-Key": str(uuid.uuid4()),
    }
    headers.update(overrides)
    return headers


def seed_internal_skill(account: dict, *, name: str = SKILL_NAME) -> str:
    """一个已发布、已绑定到活跃 Agent 的内部技能。"""
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        agent = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? ORDER BY name LIMIT 1", (tenant_id,)
        ).fetchone()
        skill_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,version,"
            "created_by,scope,status) VALUES(?,?,?,?,?,TRUE,1,?,'enterprise','published')",
            (skill_id, tenant_id, name, "跨组织研究技能", "技能正文", user_id),
        )
        db.execute(
            "INSERT INTO agent_skill_bindings(id,tenant_id,agent_id,skill_id,version,enabled,created_by) "
            "VALUES(?,?,?,?,1,TRUE,?)",
            (str(uuid.uuid4()), tenant_id, agent["id"], skill_id, user_id),
        )
        db.commit()
    finally:
        db.close()
    return skill_id


def setup_partner(client, account, signing, *, allowed_skills=(SKILL_NAME,), approve=True,
                  limits=None) -> dict:
    """登记合作组织、外部 Agent 与信任策略。"""
    organization = client.post(
        "/api/a2a/organizations",
        json={"name": "Partner B", "slug": "partner-b", "issuer": ISSUER,
              "jwks": signing["jwks"], "allowed_audiences": [AUDIENCE]},
        headers=admin_headers(account),
    ).json()
    registered = client.post(
        "/api/a2a/agents/register",
        json={"card": partner_card(), "source": "partner",
              "source_url": "https://partner.example/.well-known/agent-card.json"},
        headers=admin_headers(account),
    ).json()
    agent_id = registered["agent_id"]
    client.post(
        f"/api/a2a/agents/{agent_id}/organization",
        json={"organization_id": organization["id"]},
        headers=admin_headers(account),
    )
    body = {"organization_id": organization["id"], "agent_id": agent_id,
            "allowed_skills": list(allowed_skills)}
    if limits:
        body["limits"] = limits
    policy = client.post("/api/a2a/trust-policies", json=body, headers=admin_headers(account)).json()
    if approve:
        client.post(f"/api/a2a/trust-policies/{policy['id']}/approve", headers=admin_headers(account))
    return {"organization": organization, "agent_id": agent_id, "policy": policy}


def send_message(client, slug: str, bearer: str, *, skill: str = SKILL_NAME,
                 text: str = "请调研企业知识平台的技术选型", headers: dict | None = None,
                 classification: str = "public", method: str = "SendMessage") -> httpx.Response:
    body = {
        "jsonrpc": "2.0",
        "id": str(uuid.uuid4()),
        "method": method,
        "params": {
            "message": {
                "messageId": str(uuid.uuid4()),
                "role": "ROLE_USER",
                "parts": [{"text": text}],
            },
            "metadata": {"skillId": skill, "dataClassification": classification},
        },
    }
    return client.post(f"/a2a/{slug}/rpc", json=body, headers=headers or protocol_headers(bearer))


def rpc(client, slug: str, bearer: str, method: str, params: dict, **header_overrides) -> httpx.Response:
    body = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": method, "params": params}
    return client.post(
        f"/a2a/{slug}/rpc", json=body, headers=protocol_headers(bearer, **header_overrides)
    )


# --------------------------------------------------------------------------- #
# 内部执行替身：真实写 agent_runs / execution_runs / run_events
# --------------------------------------------------------------------------- #

class FakeRun:
    """确定性的内部执行：按脚本发事件，并把 Run 落到真实表上。"""

    def __init__(self) -> None:
        self.script: list[dict] = []
        self.status = "completed"
        self.answer = "这是内部 Agent 的回答"
        self.calls: list[dict] = []
        self.hold: threading.Event | None = None
        self.started = threading.Event()

    async def __call__(self, kb_id, body, auth, db, *, on_event=None, tool_policy=None, **kwargs):
        import asyncio

        from services.api.execution_events import append_run_event, ensure_execution_run

        run_id = str(uuid.uuid4())
        conversation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
            "VALUES(?,?,?,?,?)",
            (conversation_id, auth["tenant"], auth["sub"], kb_id, "a2a"),
        )
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,conversation_id,question,status,"
            "allowed_tools,max_risk_level,root_run_id,delegation_depth,sandbox_profile,permission_mode) "
            "VALUES(?,?,?,?,?,?,'running',?,'MEDIUM',?,0,'standard','default')",
            (run_id, auth["tenant"], auth["sub"], body.agent_id, conversation_id, body.question,
             json.dumps((tool_policy or {}).get("allowed_tools") or []), run_id),
        )
        ensure_execution_run(db, auth["tenant"], run_id, status="running", created_by=auth["sub"])
        db.commit()
        self.calls.append({"run_id": run_id, "question": body.question, "tool_policy": tool_policy,
                           "skill_ids": list(body.skill_selection.skill_ids),
                           "permission_mode": body.permission_mode})
        self.started.set()

        async def emit(event: dict) -> None:
            append_run_event(auth["tenant"], run_id, event, created_by=auth["sub"])
            if on_event is not None:
                await on_event(event)

        await emit({"type": "run", "run_id": run_id, "status": "running", "agent_id": body.agent_id})
        while self.hold is not None and not self.hold.is_set():
            await asyncio.sleep(0.05)
        for event in self.script:
            await emit(event)
        await emit({"type": "answer", "answer": self.answer})
        await emit({"type": "done", "run_id": run_id, "status": self.status})
        return {"run_id": run_id, "status": self.status, "answer": self.answer}


@pytest.fixture
def fake_run(monkeypatch):
    run = FakeRun()
    monkeypatch.setattr(
        gateway.A2AGateway, "_resolve_run_agent", lambda self: run
    )
    return run


# --------------------------------------------------------------------------- #
# Agent Card 发布
# --------------------------------------------------------------------------- #

def test_card_is_published_from_real_registries(client):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    response = client.get(f"/a2a/{account['tenant_slug']}/.well-known/agent-card.json")
    assert response.status_code == 200, response.text
    card = response.json()
    assert [item["id"] for item in card["skills"]] == [SKILL_NAME]
    assert card["supportedInterfaces"][0]["url"] == f"{PUBLIC_BASE}/a2a/{account['tenant_slug']}/rpc"
    assert card["supportedInterfaces"][0]["protocolBinding"] == "JSONRPC"
    assert card["capabilities"]["streaming"] is True
    assert card["capabilities"]["pushNotifications"] is False
    assert "partnerBearer" in card["securitySchemes"]
    assert card["securityRequirements"][0]["schemes"]["partnerBearer"]["list"] == ["a2a.invoke"]


def test_card_is_not_published_without_a_real_endpoint(client, monkeypatch):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    monkeypatch.setenv("IPX_A2A_PUBLIC_BASE_URL", "")
    response = client.get(f"/a2a/{account['tenant_slug']}/.well-known/agent-card.json")
    assert response.status_code == 503
    assert "IPX_A2A_PUBLIC_BASE_URL" in response.json()["error"]["message"]


def test_unpublished_skill_never_appears_on_the_card(client):
    """没有可对外提供的能力时不发布 Card，而不是发一张空 Card。"""
    account = register_account("A2A Server Tenant")
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO skill_definitions(id,tenant_id,name,description,content,enabled,version,"
            "created_by,scope,status) VALUES(?,?,'draft-skill','未发布','正文',TRUE,1,?,'enterprise','draft')",
            (str(uuid.uuid4()), tenant_id, account["user"]["id"]),
        )
        db.commit()
    finally:
        db.close()
    response = client.get(f"/a2a/{account['tenant_slug']}/.well-known/agent-card.json")
    assert response.status_code == 503
    assert "技能" in response.json()["error"]["message"]


def test_unknown_tenant_is_not_served(client):
    assert client.get("/a2a/no-such-tenant/.well-known/agent-card.json").status_code == 404
    assert client.post("/a2a/no-such-tenant/rpc", json={}).status_code == 404


# --------------------------------------------------------------------------- #
# 身份认证
# --------------------------------------------------------------------------- #

def test_missing_token_is_rejected(client):
    account = register_account("A2A Server Tenant")
    response = client.post(
        f"/a2a/{account['tenant_slug']}/rpc",
        json={"jsonrpc": "2.0", "id": "1", "method": "GetTask", "params": {"id": str(uuid.uuid4())}},
        headers={"A2A-Version": "1.0"},
    )
    assert response.status_code == 401


def test_protocol_version_header_is_required(client):
    account = register_account("A2A Server Tenant")
    headers = protocol_headers("whatever")
    headers.pop("A2A-Version")
    response = client.post(
        f"/a2a/{account['tenant_slug']}/rpc",
        json={"jsonrpc": "2.0", "id": "1", "method": "GetTask", "params": {"id": "x"}},
        headers=headers,
    )
    assert response.status_code == 400
    assert "A2A-Version" in response.json()["error"]["message"]


@pytest.mark.parametrize("claims, expected", [
    ({"exp": int(time.time()) - 60, "iat": int(time.time()) - 660}, "过期"),
    ({"aud": "https://other.example/a2a"}, "受众"),
    ({"iss": "https://unknown.example"}, "未登记的签发者"),
    ({"scope": "a2a.read"}, "授权范围"),
])
def test_invalid_tokens_are_rejected(client, signing, claims, expected):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    setup_partner(client, account, signing)
    response = send_message(client, account["tenant_slug"], token(signing, **claims))
    assert response.status_code == 401
    assert expected in response.json()["error"]["message"]


def test_internal_token_cannot_impersonate_a_partner(client, signing):
    """IPX 内部令牌是 HS256，在跨组织入口必然失败。"""
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    setup_partner(client, account, signing)
    response = send_message(client, account["tenant_slug"], account["access_token"])
    assert response.status_code == 401


def test_wrong_signing_key_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    setup_partner(client, account, signing)
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = other.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    forged = jwt.encode(
        {"iss": ISSUER, "sub": "svc-b", "aud": AUDIENCE, "iat": int(time.time()),
         "exp": int(time.time()) + 600, "scope": "a2a.invoke"},
        pem, algorithm="RS256", headers={"kid": "k1"},
    )
    response = send_message(client, account["tenant_slug"], forged)
    assert response.status_code == 401


def test_unknown_kid_is_rejected_instead_of_skipping_verification(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    setup_partner(client, account, signing)
    forged = jwt.encode(
        {"iss": ISSUER, "sub": "svc-b", "aud": AUDIENCE, "iat": int(time.time()),
         "exp": int(time.time()) + 600, "scope": "a2a.invoke"},
        signing["pem"], algorithm="RS256", headers={"kid": "unknown-kid"},
    )
    response = send_message(client, account["tenant_slug"], forged)
    assert response.status_code == 401


# --------------------------------------------------------------------------- #
# 信任闸门
# --------------------------------------------------------------------------- #

def test_untrusted_agent_is_rejected_before_any_task_exists(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing, approve=False)
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"])
    )
    assert response.status_code == 403
    assert "pending" in response.json()["error"]["message"]
    db = database.connect(account["user"]["tenant_id"])
    try:
        total = db.execute("SELECT COUNT(*) AS total FROM a2a_tasks").fetchone()["total"]
    finally:
        db.close()
    assert total == 0


def test_revoked_trust_rejects_new_submissions(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    allowed = send_message(client, account["tenant_slug"], bearer)
    assert allowed.status_code == 200, allowed.text

    client.post(
        f"/api/a2a/trust-policies/{partner['policy']['id']}/revoke", headers=admin_headers(account)
    )
    denied = send_message(client, account["tenant_slug"], bearer)
    assert denied.status_code == 403
    assert "revoked" in denied.json()["error"]["message"]


def test_unauthorized_skill_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing, allowed_skills=("other-skill",))
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"])
    )
    assert response.status_code == 403
    assert "Skill 未获授权" in response.json()["error"]["message"]


def test_unauthorized_data_classification_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"]),
        classification="restricted",
    )
    assert response.status_code == 403
    assert "restricted" in response.json()["error"]["message"]


def test_missing_skill_declaration_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    body = {
        "jsonrpc": "2.0", "id": "1", "method": "SendMessage",
        "params": {"message": {"messageId": str(uuid.uuid4()), "role": "ROLE_USER",
                               "parts": [{"text": "问题"}]}},
    }
    response = client.post(
        f"/a2a/{account['tenant_slug']}/rpc", json=body,
        headers=protocol_headers(token(signing, agent_id=partner["agent_id"])),
    )
    assert response.status_code == 400
    assert "skillId" in response.json()["error"]["message"]


def test_non_text_parts_are_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    body = {
        "jsonrpc": "2.0", "id": "1", "method": "SendMessage",
        "params": {
            "message": {"messageId": str(uuid.uuid4()), "role": "ROLE_USER",
                        "parts": [{"url": "https://evil.example/file.pdf"}]},
            "metadata": {"skillId": SKILL_NAME},
        },
    }
    response = client.post(
        f"/a2a/{account['tenant_slug']}/rpc", json=body,
        headers=protocol_headers(token(signing, agent_id=partner["agent_id"])),
    )
    assert response.status_code == 400


def test_oversized_body_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"]),
        text="问" * 4000,
    )
    assert response.status_code == 400


# --------------------------------------------------------------------------- #
# 请求级防重放与幂等
# --------------------------------------------------------------------------- #

def test_nonce_is_required_for_mutations(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)
    headers.pop("X-A2A-Nonce")
    response = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert response.status_code == 400


def test_replayed_nonce_is_rejected(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)
    first = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert first.status_code == 200, first.text
    replay = send_message(
        client, account["tenant_slug"], bearer,
        headers=protocol_headers(bearer, **{"X-A2A-Nonce": headers["X-A2A-Nonce"]}),
    )
    assert replay.status_code == 409
    assert "nonce" in replay.json()["error"]["message"]


def test_stale_timestamp_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer, **{"X-A2A-Timestamp": str(int(time.time()) - 3600)})
    response = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert response.status_code == 400


def test_missing_idempotency_key_is_rejected(client, signing):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)
    headers.pop("Idempotency-Key")
    response = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert response.status_code == 400


# --------------------------------------------------------------------------- #
# 任务生命周期
# --------------------------------------------------------------------------- #

def test_task_is_created_executed_and_delivered(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    response = send_message(client, account["tenant_slug"], bearer)
    assert response.status_code == 200, response.text
    task = response.json()["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert task["artifacts"][0]["parts"][0]["text"] == fake_run.answer
    # 消息交换：调用方的消息进入任务历史，而不是被悄悄丢掉。
    assert any(
        part.get("text") == "请调研企业知识平台的技术选型"
        for message in task.get("history", [])
        for part in message.get("parts", [])
    )

    fetched = rpc(client, account["tenant_slug"], bearer, "GetTask", {"id": task["id"]})
    assert fetched.status_code == 200
    assert fetched.json()["result"]["id"] == task["id"]

    db = database.connect(account["user"]["tenant_id"])
    try:
        row = db.execute(
            "SELECT state, internal_run_id, organization_id, skill_id, protocol_state "
            "FROM a2a_tasks WHERE id=?",
            (task["id"],),
        ).fetchone()
        events = db.execute(
            "SELECT event_type FROM a2a_task_events WHERE task_id=? ORDER BY sequence",
            (task["id"],),
        ).fetchall()
        run_events = db.execute(
            "SELECT COUNT(*) AS total FROM run_events WHERE run_id=?", (row["internal_run_id"],)
        ).fetchone()
    finally:
        db.close()
    assert row["state"] == "completed"
    assert row["internal_run_id"] == fake_run.calls[0]["run_id"]
    assert row["organization_id"] == partner["organization"]["id"]
    assert row["skill_id"] == SKILL_NAME
    kinds = {item["event_type"] for item in events}
    assert "authorization.checked" in kinds
    assert "state.completed" in kinds
    # Run / Trace 关联：内部 Run 的事件落在既有 run_events 上。
    assert int(run_events["total"]) > 0


def test_internal_skill_and_permission_mode_are_forced(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    skill_id = seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"])
    )
    assert response.status_code == 200, response.text
    call = fake_run.calls[0]
    assert call["skill_ids"] == [skill_id]
    assert call["permission_mode"] == "default"
    assert call["tool_policy"]["max_risk_level"] == "MEDIUM"


def test_idempotent_submission_returns_the_same_task(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)
    first = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert first.status_code == 200, first.text
    task_id = first.json()["result"]["task"]["id"]

    second = send_message(
        client, account["tenant_slug"], bearer,
        headers=protocol_headers(bearer, **{"Idempotency-Key": headers["Idempotency-Key"]}),
    )
    assert second.status_code == 200, second.text
    assert second.json()["result"]["task"]["id"] == task_id
    assert len(fake_run.calls) == 1


def test_concurrent_submissions_with_the_same_key_run_once(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    key = str(uuid.uuid4())
    results: list[httpx.Response] = []

    def submit() -> None:
        results.append(send_message(
            client, account["tenant_slug"], bearer,
            headers=protocol_headers(bearer, **{"Idempotency-Key": key}),
        ))

    threads = [threading.Thread(target=submit) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert len(results) == 2
    assert {item.status_code for item in results} <= {200, 409}
    assert len(fake_run.calls) == 1


def test_streaming_emits_status_and_artifact_events(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    fake_run.script = [
        {"type": "plan", "steps": [{"step_id": "s1", "tool": "knowledge_search"}]},
        {"type": "step_started", "step_id": "s1", "tool": "knowledge_search"},
        {"type": "step_finished", "step_id": "s1", "tool": "knowledge_search", "status": "completed"},
    ]
    partner = setup_partner(client, account, signing)
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"]),
        method="SendStreamingMessage",
    )
    assert response.status_code == 200, response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    kinds = {next(iter(item["result"].keys())) for item in events if "result" in item}
    assert "artifactUpdate" in kinds
    assert kinds & {"statusUpdate", "task"}


def test_task_can_be_cancelled_while_running(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    fake_run.hold = threading.Event()
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    holder: dict[str, httpx.Response] = {}

    def submit() -> None:
        holder["response"] = send_message(
            client, account["tenant_slug"], bearer, method="SendStreamingMessage"
        )

    thread = threading.Thread(target=submit)
    thread.start()
    assert fake_run.started.wait(timeout=30)
    cancelled = rpc(client, account["tenant_slug"], bearer, "CancelTask",
                    {"id": _current_task_id(account)})
    fake_run.hold.set()
    thread.join(timeout=60)

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["result"]["status"]["state"] == "TASK_STATE_CANCELED"


def test_trust_revocation_during_execution_stops_the_task(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    fake_run.hold = threading.Event()
    partner = setup_partner(client, account, signing, limits={"revocationMode": "immediate"})
    bearer = token(signing, agent_id=partner["agent_id"])
    holder: dict[str, httpx.Response] = {}

    def submit() -> None:
        holder["response"] = send_message(
            client, account["tenant_slug"], bearer, method="SendStreamingMessage"
        )

    thread = threading.Thread(target=submit)
    thread.start()
    assert fake_run.started.wait(timeout=30)
    task_id = _current_task_id(account)
    client.post(
        f"/api/a2a/trust-policies/{partner['policy']['id']}/revoke", headers=admin_headers(account)
    )
    thread.join(timeout=60)

    db = database.connect(account["user"]["tenant_id"])
    try:
        row = db.execute("SELECT state, terminal_reason FROM a2a_tasks WHERE id=?", (task_id,)).fetchone()
    finally:
        db.close()
    assert row["state"] == "revoked"
    assert "撤销" in row["terminal_reason"]


def test_paused_task_is_not_re_executed(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    fake_run.status = "waiting_approval"
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)
    first = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert first.status_code == 200, first.text
    task = first.json()["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"

    second = send_message(
        client, account["tenant_slug"], bearer,
        headers=protocol_headers(bearer, **{"Idempotency-Key": headers["Idempotency-Key"]}),
    )
    assert second.status_code == 200, second.text
    assert second.json()["result"]["task"]["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
    assert len(fake_run.calls) == 1


def test_paused_task_is_revoked_when_trust_disappears(client, signing, fake_run):
    """暂停期间被撤销的信任，在恢复检查点上必须生效。"""
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    fake_run.status = "waiting_approval"
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)
    first = send_message(client, account["tenant_slug"], bearer, headers=headers)
    assert first.status_code == 200, first.text
    task_id = first.json()["result"]["task"]["id"]

    client.post(
        f"/api/a2a/trust-policies/{partner['policy']['id']}/revoke", headers=admin_headers(account)
    )
    second = send_message(
        client, account["tenant_slug"], bearer,
        headers=protocol_headers(bearer, **{"Idempotency-Key": headers["Idempotency-Key"]}),
    )
    assert second.status_code == 200, second.text
    assert second.json()["result"]["task"]["status"]["state"] == "TASK_STATE_REJECTED"

    db = database.connect(account["user"]["tenant_id"])
    try:
        row = db.execute("SELECT state, terminal_reason FROM a2a_tasks WHERE id=?", (task_id,)).fetchone()
        checkpoints = db.execute(
            "SELECT payload->>'checkpoint' AS checkpoint FROM a2a_task_events "
            "WHERE task_id=? AND event_type='authorization.checked'",
            (task_id,),
        ).fetchall()
    finally:
        db.close()
    assert row["state"] == "revoked"
    assert "resume" in {item["checkpoint"] for item in checkpoints}


def test_failed_internal_run_marks_the_task_failed(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    fake_run.status = "failed"
    fake_run.answer = ""
    partner = setup_partner(client, account, signing)
    response = send_message(
        client, account["tenant_slug"], token(signing, agent_id=partner["agent_id"])
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"]["task"]["status"]["state"] == "TASK_STATE_FAILED"


# --------------------------------------------------------------------------- #
# 隔离
# --------------------------------------------------------------------------- #

def test_task_list_only_returns_the_callers_tasks(client, signing, fake_run):
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    send_message(client, account["tenant_slug"], bearer)
    listed = rpc(client, account["tenant_slug"], bearer, "ListTasks", {"pageSize": 10})
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["result"]["tasks"]) == 1


def test_other_organization_cannot_read_a_task(client, signing, fake_run):
    """同一租户内，别的组织拿到任务 id 也读不到。"""
    account = register_account("A2A Server Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    created = send_message(client, account["tenant_slug"], bearer)
    task_id = created.json()["result"]["task"]["id"]

    client.post(
        "/api/a2a/organizations",
        json={"name": "Partner C", "slug": "partner-c", "issuer": "https://c.example",
              "jwks": signing["jwks"], "allowed_audiences": [AUDIENCE]},
        headers=admin_headers(account),
    )
    other_bearer = token(signing, iss="https://c.example", agent_id=None)
    response = rpc(client, account["tenant_slug"], other_bearer, "GetTask", {"id": task_id})
    assert response.status_code == 200
    assert "error" in response.json()


def test_cross_tenant_request_cannot_authenticate(client, signing, fake_run):
    owner = register_account("A2A Server Owner")
    other = register_account("A2A Server Other")
    seed_internal_skill(owner)
    partner = setup_partner(client, owner, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    created = send_message(client, owner["tenant_slug"], bearer)
    task_id = created.json()["result"]["task"]["id"]
    response = rpc(client, other["tenant_slug"], bearer, "GetTask", {"id": task_id})
    assert response.status_code == 401


# --------------------------------------------------------------------------- #
# 纯逻辑
# --------------------------------------------------------------------------- #

def test_revocation_mode_defaults_to_safe_stop():
    assert tasks.limits_of(None)["revocation_mode"] == "safe_stop"
    assert tasks.limits_of({"limits": {"revocationMode": "immediate"}})["revocation_mode"] == "immediate"
    assert tasks.limits_of({"limits": {"revocationMode": "nonsense"}})["revocation_mode"] == "safe_stop"


def test_limits_default_to_the_conservative_profile():
    limits = tasks.limits_of(None)
    assert limits["max_concurrent_tasks"] == config.DEFAULT_MAX_CONCURRENT_TASKS
    assert limits["max_risk_level"] == "MEDIUM"
    assert limits["permission_mode"] == "default"


def _current_task_id(account: dict) -> str:
    db = database.connect(account["user"]["tenant_id"])
    try:
        row = db.execute("SELECT id FROM a2a_tasks ORDER BY created_at DESC LIMIT 1").fetchone()
    finally:
        db.close()
    assert row is not None
    return str(row["id"])
