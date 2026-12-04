"""A2A 持久化事件流：按序号恢复订阅与跨副本一致性。

事件存在 PostgreSQL 里，所以「任务在实例 A 上执行，客户端连到实例 B 恢复订阅」
与「服务重启后重建事件流」是同一件事：任何实例都能用同一个序号回答同一批事件。
本文件用两个真实的 uvicorn 实例验证这一点。
"""
from __future__ import annotations

import json
import socket
import threading
import time
import uuid

import httpx
import pytest

from conftest import register_account
from services.a2a.server import config, gateway
from services.api import database
from services.api.main import app

from test_a2a_server import (  # noqa: F401 - 复用夹具与工具
    AUDIENCE,
    FakeRun,
    admin_headers,
    a2a_env,
    client,
    fake_run,
    live_server,
    partner_card,
    protocol_headers,
    seed_internal_skill,
    send_message,
    setup_partner,
    signing,
    token,
)


def _free_port() -> int:
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


@pytest.fixture(scope="module")
def second_instance(_test_database):
    """第二个 IPX 实例，与第一个共用同一个 PostgreSQL。"""
    import uvicorn

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "第二个实例未能启动"
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=15)


def _events(client, slug: str, bearer: str, task_id: str, after: int = 0) -> dict:
    response = client.get(
        f"/a2a/{slug}/tasks/{task_id}/events",
        params={"after": after},
        headers={"Authorization": f"Bearer {bearer}", "A2A-Version": "1.0"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_protocol_events_are_persisted_in_order(client, signing, fake_run):
    account = register_account("A2A Events Tenant")
    seed_internal_skill(account)
    fake_run.script = [
        {"type": "step_started", "step_id": "s1", "tool": "knowledge_search"},
        {"type": "step_finished", "step_id": "s1", "tool": "knowledge_search", "status": "completed"},
    ]
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    created = send_message(client, account["tenant_slug"], bearer)
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["task"]["id"]

    payload = _events(client, account["tenant_slug"], bearer, task_id)
    sequences = [item["sequence"] for item in payload["events"]]
    assert sequences == sorted(sequences)
    assert len(set(sequences)) == len(sequences)
    kinds = {item["eventType"] for item in payload["events"]}
    assert "protocol.status_update" in kinds
    assert "protocol.artifact_update" in kinds
    assert payload["terminal"] is True
    assert payload["lastSequence"] == sequences[-1]


def test_resume_from_a_sequence_returns_only_later_events(client, signing, fake_run):
    account = register_account("A2A Events Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    created = send_message(client, account["tenant_slug"], bearer)
    task_id = created.json()["result"]["task"]["id"]

    everything = _events(client, account["tenant_slug"], bearer, task_id)
    cursor = everything["events"][1]["sequence"]
    resumed = _events(client, account["tenant_slug"], bearer, task_id, after=cursor)
    assert [item["sequence"] for item in resumed["events"]] == [
        item["sequence"] for item in everything["events"] if item["sequence"] > cursor
    ]
    assert resumed["events"][0]["sequence"] == cursor + 1 or resumed["events"] == []


def test_events_are_readable_from_another_instance(second_instance, client, signing, fake_run):
    """任务在实例 A 执行，客户端从实例 B 恢复订阅：事件流来自 PostgreSQL。"""
    account = register_account("A2A Events Tenant")
    seed_internal_skill(account)
    fake_run.script = [{"type": "step_started", "step_id": "s1", "tool": "knowledge_search"}]
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    created = send_message(client, account["tenant_slug"], bearer)
    assert created.status_code == 200, created.text
    task_id = created.json()["result"]["task"]["id"]

    with httpx.Client(base_url=second_instance, timeout=60) as other:
        remote = _events(other, account["tenant_slug"], bearer, task_id)
    local = _events(client, account["tenant_slug"], bearer, task_id)
    assert remote["events"] == local["events"]
    assert remote["lastSequence"] == local["lastSequence"]


def test_following_a_running_task_from_another_instance(second_instance, client, signing, fake_run):
    """实例 B 上的订阅能看到实例 A 执行期间产生的事件，并在终态后收尾。"""
    account = register_account("A2A Events Tenant")
    seed_internal_skill(account)
    fake_run.hold = threading.Event()
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    headers = protocol_headers(bearer)

    holder: dict[str, httpx.Response] = {}

    def submit() -> None:
        holder["response"] = send_message(
            client, account["tenant_slug"], bearer, headers=headers, method="SendStreamingMessage"
        )

    thread = threading.Thread(target=submit)
    thread.start()
    assert fake_run.started.wait(timeout=30)
    db = database.connect(account["user"]["tenant_id"])
    try:
        task_id = str(db.execute("SELECT id FROM a2a_tasks ORDER BY created_at DESC LIMIT 1").fetchone()["id"])
    finally:
        db.close()

    collected: list[dict] = []

    def follow() -> None:
        with httpx.Client(base_url=second_instance, timeout=60) as other:
            with other.stream(
                "GET", f"/a2a/{account['tenant_slug']}/tasks/{task_id}/events",
                params={"after": 0, "follow": "true"},
                headers={"Authorization": f"Bearer {bearer}", "A2A-Version": "1.0"},
            ) as response:
                for line in response.iter_lines():
                    if line.startswith("data: "):
                        collected.append(json.loads(line[6:]))

    watcher = threading.Thread(target=follow)
    watcher.start()
    time.sleep(1.5)
    fake_run.hold.set()
    thread.join(timeout=60)
    watcher.join(timeout=60)

    assert collected, "跨副本订阅没有收到任何事件"
    sequences = [item["sequence"] for item in collected]
    assert sequences == sorted(sequences)
    assert {item["eventType"] for item in collected} & {
        "protocol.status_update", "protocol.artifact_update", "protocol.task"
    }


def test_events_of_another_organization_are_not_readable(client, signing, fake_run):
    account = register_account("A2A Events Tenant")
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
    other = token(signing, iss="https://c.example", agent_id=None)
    response = client.get(
        f"/a2a/{account['tenant_slug']}/tasks/{task_id}/events",
        headers={"Authorization": f"Bearer {other}", "A2A-Version": "1.0"},
    )
    assert response.status_code == 404


def test_events_endpoint_requires_authentication(client, signing, fake_run):
    account = register_account("A2A Events Tenant")
    seed_internal_skill(account)
    partner = setup_partner(client, account, signing)
    bearer = token(signing, agent_id=partner["agent_id"])
    created = send_message(client, account["tenant_slug"], bearer)
    task_id = created.json()["result"]["task"]["id"]
    response = client.get(
        f"/a2a/{account['tenant_slug']}/tasks/{task_id}/events",
        headers={"A2A-Version": "1.0"},
    )
    assert response.status_code == 401
