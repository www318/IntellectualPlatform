"""Temporal 引擎的协作 API：与数据库模式同契约，命令结果靠回查确认。

这里用替身替换工作流客户端，只验证 HTTP 层的语义：信号名与参数顺序、
``command_id`` 回查、业务拒绝到状态码的映射，以及「还没处理」不等于失败。
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from services.api.routers import collaboration_temporal
from services.api import collaboration_store
from services.api.database import get_db
from services.api.security import current_user

AUTH = {"tenant": "tenant-temporal", "sub": "user-temporal"}


def _body(**overrides) -> dict:
    body = {
        "objective": "评估新供应商并生成报告",
        "tasks": [
            {"id": "collect", "title": "收集资料", "requires": ["research"]},
            {"id": "analyze", "title": "财务分析", "requires": ["finance"],
             "depends_on": ["collect"]},
        ],
        "agents": [
            {"id": "a-research", "capabilities": ["research"]},
            {"id": "a-finance", "capabilities": ["finance"]},
        ],
    }
    body.update(overrides)
    return body


class _WorkflowMissing(LookupError):
    """替身版的 CollaborationWorkflowMissing。"""


class _FakeTemporal:
    CollaborationWorkflowMissing = _WorkflowMissing

    def __init__(self) -> None:
        self.started: list[dict] = []
        self.actors: list[str] = []
        self.sent: list[tuple[str, tuple]] = []
        self.results: dict[str, dict] = {}
        self.snapshot: dict | None = None
        self.next_result = {"ok": True, "kind": "ok", "message": "", "result": None}

    async def start_collaboration(self, run: dict, *, actor: str = "") -> str:
        self.started.append(run)
        self.actors.append(actor)
        self.snapshot = {
            "run": run,
            "version": 0,
            "terminal": False,
            "ready_tasks": ["collect"],
            "command_results": {},
        }
        return str(run["run_id"])

    async def state(self, run_id: str) -> dict:
        if self.snapshot is None:
            raise _WorkflowMissing(f"collaboration {run_id} not found")
        self.snapshot["version"] += 1
        return self.snapshot

    async def send(self, run_id: str, signal: str, *args) -> None:
        if self.snapshot is None:
            raise _WorkflowMissing(f"collaboration {run_id} not found")
        self.sent.append((signal, args))
        self.results[args[-2]] = self.next_result

    async def await_command(self, run_id: str, command_id: str) -> dict:
        return self.results.get(command_id, {"ok": "unknown", "kind": "pending", "message": ""})


class _FakeDB:
    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def execute(self, *_args, **_kwargs):
        return _FakeRow()


class _FakeRow:
    def fetchone(self):
        return None



@pytest.fixture(name="fake")
def fixture_fake(monkeypatch):
    fake = _FakeTemporal()
    monkeypatch.setattr(collaboration_temporal, "temporal", fake)
    monkeypatch.setattr(collaboration_store, "register_temporal_workflow", lambda *_a, **_k: None)
    monkeypatch.setattr(collaboration_store, "set_temporal_lifecycle", lambda *_a, **_k: True)
    app = FastAPI()
    app.include_router(collaboration_temporal.router)
    app.dependency_overrides[current_user] = lambda: AUTH
    app.dependency_overrides[get_db] = lambda: _FakeDB()
    with TestClient(app) as client:
        yield fake, client


def test_create_starts_the_workflow_and_returns_its_state(fake):
    temporal, client = fake

    created = client.post("/api/collaborations", json=_body())

    assert created.status_code == 201, created.text
    run = created.json()
    assert run["ready_tasks"] == ["collect"]
    assert run["terminal"] is False
    assert run["tasks"]["collect"]["assignee"] == "a-research"
    assert run["assignments"] == {"collect": "a-research", "analyze": "a-finance"}
    assert temporal.started[0]["run_id"] == run["run_id"]
    assert temporal.actors == [AUTH["sub"]]


def test_commands_carry_the_acting_user_for_the_audit_trail(fake):
    temporal, client = fake
    run_id = client.post("/api/collaborations", json=_body()).json()["run_id"]

    assert client.post(f"/api/collaborations/{run_id}/tasks/collect/start").status_code == 200
    assert client.post(f"/api/collaborations/{run_id}/tasks/collect/complete",
                       json={"result": {"ok": True}}).status_code == 200
    assert client.post(f"/api/collaborations/{run_id}/review",
                       json={"verdict": "ACCEPT"}).status_code == 200

    assert [signal for signal, _ in temporal.sent] == ["start_task", "complete_task", "review"]
    for _, args in temporal.sent:
        command_id, actor = args[-2], args[-1]
        assert len(command_id) == 32
        assert actor == AUTH["sub"]


def test_invalid_graph_never_reaches_the_workflow(fake):
    temporal, client = fake

    cyclic = client.post("/api/collaborations", json=_body(tasks=[
        {"id": "a", "title": "A", "depends_on": ["b"]},
        {"id": "b", "title": "B", "depends_on": ["a"]},
    ]))
    assert cyclic.status_code == 422
    assert "cycle" in cyclic.json()["detail"]

    incapable = client.post("/api/collaborations", json=_body(
        agents=[{"id": "a-research", "capabilities": ["research"]}]))
    assert incapable.status_code == 409
    assert temporal.started == []


def test_commands_carry_a_command_id_that_is_polled_back(fake):
    temporal, client = fake
    run_id = client.post("/api/collaborations", json=_body()).json()["run_id"]
    temporal.next_result = {"ok": True, "kind": "ok", "message": "",
                            "result": {"task_id": "collect", "status": "RUNNING"}}

    started = client.post(f"/api/collaborations/{run_id}/tasks/collect/start")

    assert started.status_code == 200
    signal, args = temporal.sent[-1]
    assert signal == "start_task"
    assert args[0] == "collect"
    assert temporal.results[args[-2]]["ok"] is True
    assert started.json()["result"] == {"task_id": "collect", "status": "RUNNING"}


def test_business_rejections_keep_their_http_semantics(fake):
    temporal, client = fake
    run_id = client.post("/api/collaborations", json=_body()).json()["run_id"]

    temporal.next_result = {"ok": False, "kind": "invalid", "message": "任务已被阻塞"}
    rejected = client.post(f"/api/collaborations/{run_id}/tasks/analyze/start")
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "任务已被阻塞"

    temporal.next_result = {"ok": False, "kind": "not_found", "message": "no such task"}
    assert client.post(f"/api/collaborations/{run_id}/tasks/ghost/start").status_code == 404

    temporal.next_result = {"ok": False, "kind": "conflict", "message": "no agent"}
    assert client.post(f"/api/collaborations/{run_id}/review",
                       json={"verdict": "ACCEPT"}).status_code == 409


def test_unprocessed_command_is_accepted_not_failed(fake):
    temporal, client = fake
    run_id = client.post("/api/collaborations", json=_body()).json()["run_id"]
    temporal.next_result = {"ok": "unknown", "kind": "pending", "message": ""}

    response = client.post(f"/api/collaborations/{run_id}/review", json={"verdict": "ACCEPT"})

    assert response.status_code == 200
    assert response.json()["accepted"] is True


def test_unknown_workflow_is_404(fake):
    temporal, client = fake

    assert client.get("/api/collaborations/does-not-exist").status_code == 404
    missing = client.post("/api/collaborations/does-not-exist/tasks/a/start")
    assert missing.status_code == 404
    assert temporal.sent == []
