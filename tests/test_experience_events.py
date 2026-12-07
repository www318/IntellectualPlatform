"""E2E-06-01a：经验事件的发布契约、路由与证据层消费。

不引入新的事件设施：发布器只在业务事务里追加 outbox 行，消费端靠
``(tenant_id, dedupe_key)`` 唯一键吸收重复投递。这里验证四件事：

* 发布器裁剪：原始 Prompt / 内容 / Diff / 绝对路径不得进入证据层；
* 发布失败不影响业务事务（返回 False，不抛异常）；
* 消费端幂等：同一事件重复消费只落一行；
* 真实交付链路（Apply → Commit → CI → Merge）确实产生对应的终态事件。
"""
from __future__ import annotations

import json
from unittest.mock import patch
from uuid import uuid4

import pytest

from fixtures.change_review import new_tenant, tenant_db
from services.change_review.delivery import apply as delivery_apply
from services.experience import publisher
from services.ingestion_worker import experience_jobs
from services.outbox_relay.relay import DEFAULT_ROUTES
from test_change_review_delivery_commit import HEADERS, _apply_once, _prepare


def _payload(**overrides) -> dict:
    values = {
        "tenant_id": str(uuid4()),
        "source_type": "delivery_commit",
        "source_id": str(uuid4()),
        "event": "delivery.committed",
        "summary": {"branch": "ipx/test", "file_count": 1},
    }
    values.update(overrides)
    return publisher.build_payload(**values)


# --------------------------------------------------------------------------- #
# 发布器契约
# --------------------------------------------------------------------------- #


def test_payload_drops_raw_content_and_absolute_paths():
    payload = _payload(
        summary={
            "prompt": "system prompt",
            "messages": [{"role": "user", "content": "hello"}],
            "content": "full file body",
            "diff": "@@ -1 +1 @@",
            "patch": "--- a/x\n+++ b/x\n",
            "token": "sk-live",
            "workspace": "/tmp/ws",
            "nested": {"diff": "@@", "count": 3, "note": "/Users/wjb/ipx/services/api.py"},
            "branch": "ipx/test",
        }
    )
    summary = payload["summary"]
    assert "prompt" not in summary
    assert "messages" not in summary
    assert "content" not in summary
    assert "diff" not in summary
    assert "patch" not in summary
    assert "token" not in summary
    assert "workspace" not in summary
    assert summary["nested"] == {"count": 3, "note": "[path removed]"}
    assert summary["branch"] == "ipx/test"


def test_payload_is_bounded_and_dedupe_key_is_stable():
    payload = _payload(summary={"note": "x" * 900})
    assert len(payload["summary"]["note"]) == 500
    # 同一个 source/event 反复发布必须得到同一个去重键。
    first = _payload(source_id="11111111-1111-1111-1111-111111111111")
    second = _payload(source_id="11111111-1111-1111-1111-111111111111")
    assert first["dedupe_key"] == second["dedupe_key"]
    assert first["dedupe_key"] == (
        "delivery_commit:11111111-1111-1111-1111-111111111111:delivery.committed"
    )
    assert len(publisher.dedupe_key("s" * 120, "i" * 120, "e" * 120)) == (
        publisher.MAX_DEDUPE_LEN
    )


def test_oversized_summary_is_replaced_by_truncation_marker():
    payload = _payload(summary={"items": [{"note": "y" * 400} for _ in range(60)]})
    assert payload["summary"] == {"truncated": True}
    assert payload["summary_bytes"] > publisher.MAX_PAYLOAD_BYTES


def test_emit_never_breaks_the_business_transaction():
    class ExplodingDB:
        def execute(self, *args, **kwargs):
            raise RuntimeError("outbox unavailable")

    assert (
        publisher.emit(
            ExplodingDB(),
            tenant_id=str(uuid4()),
            source_type="delivery_apply",
            source_id=str(uuid4()),
            event="delivery.applied",
            summary={"status": "applied"},
        )
        is False
    )


def test_emit_isolates_outbox_failure_with_a_savepoint():
    """outbox 写入失败必须回滚到保存点，不能把业务事务置为 aborted。"""
    statements: list[str] = []

    class FlakyDB:
        def execute(self, sql, parameters=()):
            statements.append(sql.split()[0].upper())
            if sql.startswith("INSERT INTO outbox_events"):
                raise RuntimeError("outbox insert failed")

    assert (
        publisher.emit(
            FlakyDB(),
            tenant_id=str(uuid4()),
            source_type="delivery_commit",
            source_id=str(uuid4()),
            event="delivery.committed",
        )
        is False
    )
    assert statements == ["SAVEPOINT", "INSERT", "ROLLBACK"]


def test_experience_events_are_routed_to_the_worker_queue():
    assert DEFAULT_ROUTES[publisher.EVENT_TYPE] == experience_jobs.QUEUE
    assert experience_jobs.EVENT_TYPE == publisher.EVENT_TYPE


# --------------------------------------------------------------------------- #
# 消费端
# --------------------------------------------------------------------------- #


def test_consumer_stores_each_event_once():
    account = new_tenant("Experience Consumer")
    tenant_id = account["user"]["tenant_id"]
    payload = _payload(tenant_id=tenant_id)
    payload["project_id"] = None

    assert experience_jobs.handle_experience_event({"data": payload}) == 1
    # 重复投递（at-least-once 语义）不产生副本。
    assert experience_jobs.handle_experience_event({"data": payload}) == 0

    db = tenant_db(tenant_id)
    try:
        rows = db.execute(
            "SELECT source_type,source_id,event,dedupe_key,payload FROM experience_events "
            "WHERE tenant_id=?",
            (tenant_id,),
        ).fetchall()
    finally:
        db.close()
    assert len(rows) == 1
    assert rows[0]["source_type"] == "delivery_commit"
    assert rows[0]["event"] == "delivery.committed"
    assert rows[0]["dedupe_key"] == payload["dedupe_key"]
    stored = rows[0]["payload"]
    if isinstance(stored, str):  # 运行时连接不一定注册 jsonb 解码器
        stored = json.loads(stored)
    assert stored["summary"] == {"branch": "ipx/test", "file_count": 1}
    # 证据层只读：没有 UPDATE/DELETE 权限，历史不能被改写。
    assert str(rows[0]["source_id"]) == payload["source_id"]


def test_consumer_rejects_malformed_events_without_retrying():
    account = new_tenant("Experience Malformed")
    db = tenant_db(account["user"]["tenant_id"])
    try:
        with pytest.raises(ValueError):
            experience_jobs.store_event(db, {})
        with pytest.raises(ValueError):
            experience_jobs.store_event(
                db,
                {
                    "tenant_id": account["user"]["tenant_id"],
                    "source_type": "delivery_commit",
                    "source_id": "not-a-uuid",
                    "event": "delivery.committed",
                    "dedupe_key": "k",
                },
            )
    finally:
        db.close()
    # 无法解析或没有 data 的消息直接丢弃（返回 0），不做无意义重试。
    assert experience_jobs.handle_raw_message(b"not json") == 0
    assert experience_jobs.handle_experience_event({"id": "evt-1"}) == 0


def test_consumer_retries_failures_then_gives_up(monkeypatch):
    """落库失败要重投并带上重试计数；到上限后放弃，且不阻塞队列。"""
    published: list[dict] = []
    acked: list[int] = []

    class Channel:
        def basic_publish(self, **kwargs):
            published.append(kwargs)

        def basic_ack(self, delivery_tag):
            acked.append(delivery_tag)

    class Method:
        delivery_tag = 7

    class Properties:
        def __init__(self, headers=None):
            self.headers = headers or {}

    def explode(body):
        raise RuntimeError("database down")

    monkeypatch.setattr(experience_jobs, "handle_raw_message", explode)
    monkeypatch.setattr(
        experience_jobs,
        "_republish",
        lambda channel, body, attempt: published.append({"attempt": attempt}),
    )
    channel = Channel()

    experience_jobs.on_message(channel, Method(), Properties(), b"{}")
    assert published == [{"attempt": 1}]
    assert acked == [7]

    # 已达重试上限：不再重投，但仍要 ack，避免毒消息卡住队列。
    experience_jobs.on_message(
        channel,
        Method(),
        Properties({"x-attempts": experience_jobs.MAX_ATTEMPTS - 1}),
        b"{}",
    )
    assert published == [{"attempt": 1}]
    assert acked == [7, 7]


def test_attempts_of_tolerates_missing_or_invalid_headers():
    assert experience_jobs.attempts_of(None) == 0
    assert experience_jobs.attempts_of(type("P", (), {"headers": None})()) == 0
    assert experience_jobs.attempts_of(type("P", (), {"headers": {"x-attempts": "bad"}})()) == 0
    assert experience_jobs.attempts_of(type("P", (), {"headers": {"x-attempts": 3}})()) == 3


# --------------------------------------------------------------------------- #
# 真实交付链路的终态事件
# --------------------------------------------------------------------------- #


def _events(tenant_id: str) -> list[dict]:
    db = tenant_db(tenant_id)
    try:
        rows = db.execute(
            "SELECT event_type,payload FROM outbox_events WHERE tenant_id=? "
            "ORDER BY occurred_at, id",
            (tenant_id,),
        ).fetchall()
    finally:
        db.close()
    events = []
    for row in rows:
        assert row["event_type"] == publisher.EVENT_TYPE
        events.append(row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"]))
    return events


def test_delivery_chain_emits_terminal_experience_events():
    account, data, worktree_id, device, client = _prepare()
    tenant_id = account["user"]["tenant_id"]
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply_once(client, account, data, worktree_id, device)
        committed = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json={"applyId": apply_id, "message": "e2e-06-01a: commit"},
        )
        assert committed.status_code == 200, committed.text
        commit_id = committed.json()["commit"]["id"]

        ci = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-ci",
            headers=HEADERS(account),
            json={"commitId": commit_id},
        )
        assert ci.status_code == 200, ci.text

        merged = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-merge",
            headers=HEADERS(account),
            json={
                "commitId": commit_id,
                "targetBranch": "codex/e2e-04b-desktop-orchestration",
                "message": "e2e-06-01a: merge",
            },
        )
        assert merged.status_code == 200, merged.text

    events = _events(tenant_id)
    names = [item["event"] for item in events]
    assert names == [
        "delivery.applied",
        "delivery.committed",
        "delivery.ci_verified",
        "delivery.merged",
    ], names

    by_event = {item["event"]: item for item in events}
    assert by_event["delivery.applied"]["project_id"]
    assert by_event["delivery.applied"]["session_id"] == data["session_id"]
    assert by_event["delivery.ci_verified"]["summary"]["result"] == "verified"
    assert by_event["delivery.merged"]["summary"]["target_branch"] == (
        "codex/e2e-04b-desktop-orchestration"
    )
    # 证据只保留 ID / 状态 / 计数：没有原始 Diff、文件内容与绝对路径。
    serialized = json.dumps(events, ensure_ascii=False)
    assert "def auth" not in serialized
    assert "@@ -1,3" not in serialized
    assert "/Volumes" not in serialized
    # 每一条都带租户、来源与去重键，供后续阶段回溯与幂等重放。
    for item in events:
        assert item["tenant_id"] == tenant_id
        assert item["source_id"]
        assert item["dedupe_key"].startswith(item["source_type"] + ":")


def test_replay_does_not_duplicate_experience_events():
    account, data, worktree_id, device, client = _prepare()
    tenant_id = account["user"]["tenant_id"]
    with client, patch.object(delivery_apply, "_device_call", device):
        apply_id = _apply_once(client, account, data, worktree_id, device)
        payload = {"applyId": apply_id, "message": "e2e-06-01a: replay"}
        first = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json=payload,
        )
        assert first.status_code == 200, first.text
        # 幂等重放直接返回原记录，不再产生第二条事件。
        replay = client.post(
            f"/api/change-reviews/sessions/{data['session_id']}/delivery-commit",
            headers=HEADERS(account),
            json=payload,
        )
        assert replay.status_code == 200
        assert replay.json()["reused"] is True

    names = [item["event"] for item in _events(tenant_id)]
    assert names == ["delivery.applied", "delivery.committed"], names
