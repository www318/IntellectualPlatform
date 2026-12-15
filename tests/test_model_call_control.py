"""Per-run model-call authorization: quota, concurrency, timeouts and fallback.

These tests drive the transport-level boundary directly instead of a full
agent run: a run's paid calls all pass through the OpenAI-compatible client,
so that is where the budget has to be enforced.
"""
from __future__ import annotations

import asyncio
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from services.api import database
from services.model_gateway import call_control
from services.model_gateway.client import (
    ChatResult,
    FallbackChatClient,
    OpenAIChatClient,
)


@pytest.fixture(autouse=True)
def _clear_call_context():
    call_control.clear_call_context()
    yield
    call_control.clear_call_context()


def _setup(
    *,
    max_requests: int = 3,
    allowed_purposes=("answer", "planner", "memory", "tool"),
    allow_fallback: bool | None = None,
    ttl_seconds: int = 120,
):
    tenant = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    db = database.connect(tenant)
    row = call_control.ensure_run_authorization(
        db,
        tenant_id=tenant, user_id=None, run_id=run_id, conversation_id=None,
        explicit_model=False,
        limits={
            "max_requests": max_requests,
            "allowed_purposes": list(allowed_purposes),
            "allow_fallback": allow_fallback,
            "ttl_seconds": ttl_seconds,
        },
    )
    return db, tenant, run_id, row


def _send_ok(transport):
    return transport


class _FakeClient:
    def __init__(self, model: str, error: Exception | None = None, text: str = "ok"):
        self.model = model
        self.error = error
        self.text = text
        self.calls = 0

    def complete(self, messages, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return ChatResult(text=self.text, model=self.model)


def test_claims_are_capped_and_denials_are_recorded():
    db, tenant, run_id, row = _setup(max_requests=2, allowed_purposes=("answer",))
    try:
        call_control.install_call_context(row)
        first = call_control.claim_model_request("answer:1", model="m")
        assert first is not None
        first.finish("completed")
        second = call_control.claim_model_request("answer:2", model="m")
        assert second is not None

        with pytest.raises(call_control.ModelCallDenied) as denied:
            call_control.claim_model_request("answer:3", model="m")
        assert denied.value.code == "quota_exhausted"
        assert "用完" in str(denied.value)

        requests = db.execute(
            "SELECT status, reason FROM model_call_requests WHERE authorization_id=? "
            "ORDER BY status, reason", (row["id"],),
        ).fetchall()
        by_status = [(item["status"], item["reason"]) for item in requests]
        assert ("completed", "") in by_status
        assert ("authorized", "") in by_status
        assert ("denied", "quota_exhausted") in by_status
        assert len(requests) == 3

        auth = db.execute(
            "SELECT used_requests, status FROM model_call_authorizations WHERE id=?",
            (row["id"],),
        ).fetchone()
        assert auth["used_requests"] == 2
        assert auth["status"] == "exhausted"
        # A denial never consumes a slot, and another denial remains a denial.
        with pytest.raises(call_control.ModelCallDenied) as again:
            call_control.claim_model_request("answer:4")
        assert again.value.code == "quota_exhausted"
        assert db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()["used_requests"] == 2

        summary = call_control.run_model_call_summary(db, tenant, run_id)
        view = summary["authorizations"][0]
        assert view["used_requests"] == 2
        assert view["remaining_requests"] == 0
        assert view["allowed_purposes"] == ["answer"]
        assert view["status"] == "exhausted"
        assert len(view["requests"]) == 4
    finally:
        db.close()


def test_concurrent_claims_never_overspend_the_last_slot():
    db, tenant, run_id, row = _setup(max_requests=3)
    try:
        def worker(index: int) -> str:
            call_control.install_call_context(row)
            try:
                claim = call_control.claim_model_request(f"parallel:{index}")
                assert claim is not None
                return "claimed"
            except call_control.ModelCallDenied as error:
                return error.code

        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(worker, range(12)))

        assert results.count("claimed") == 3
        assert results.count("quota_exhausted") == 9
        db.commit()
        used = db.execute(
            "SELECT used_requests,status FROM model_call_authorizations WHERE id=?",
            (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 3
        assert used["status"] == "exhausted"
        rows = db.execute(
            "SELECT status,count(*) AS n FROM model_call_requests WHERE authorization_id=? "
            "GROUP BY status", (row["id"],),
        ).fetchall()
        counts = {item["status"]: item["n"] for item in rows}
        assert counts == {"authorized": 3, "denied": 9}
    finally:
        db.close()


def test_m02_two_concurrent_callers_share_the_last_slot_with_one_outbound_request():
    db, tenant, run_id, row = _setup(max_requests=1)
    outbound = 0
    gate = threading.Barrier(2)
    lock = threading.Lock()

    def handler(request):
        nonlocal outbound
        with lock:
            outbound += 1
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1},
                "model": "mock-chat",
            },
        )

    def worker(index: int):
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "mock-chat", max_retries=0,
            transport=httpx.MockTransport(handler),
        )
        gate.wait(timeout=5)
        try:
            result = client.complete([{"role": "user", "content": "hi"}])
            return ("ok", result.text)
        except call_control.ModelCallDenied as error:
            return (error.code, str(error))

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, range(2)))

        assert outbound == 1
        codes = sorted(code for code, _ in results)
        assert codes == ["ok", "quota_exhausted"]
        denied = next(message for code, message in results if code == "quota_exhausted")
        assert "用完" in denied

        db.commit()
        claims = db.execute(
            "SELECT status,reason FROM model_call_requests WHERE authorization_id=? "
            "ORDER BY status", (row["id"],),
        ).fetchall()
        assert [(item["status"], item["reason"]) for item in claims] == [
            ("completed", ""), ("denied", "quota_exhausted"),
        ]
        auth = db.execute(
            "SELECT used_requests,max_requests,status FROM model_call_authorizations WHERE id=?",
            (row["id"],),
        ).fetchone()
        assert auth["used_requests"] == 1 and auth["max_requests"] == 1
        assert auth["status"] == "exhausted"
    finally:
        db.close()


def test_duplicate_request_key_is_rejected_without_charging():
    db, tenant, run_id, row = _setup(max_requests=3)
    try:
        call_control.install_call_context(row)
        claim = call_control.claim_model_request("same-key")
        assert claim is not None
        with pytest.raises(call_control.ModelCallDenied) as denied:
            call_control.claim_model_request("same-key")
        assert denied.value.code == "duplicate_request"
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 1
    finally:
        db.close()


def test_purpose_must_be_authorized():
    db, tenant, run_id, row = _setup(max_requests=3, allowed_purposes=("answer",))
    try:
        call_control.install_call_context(row)
        with call_control.call_purpose("planner"):
            with pytest.raises(call_control.ModelCallDenied) as denied:
                call_control.claim_model_request("planner:1")
        assert denied.value.code == "purpose_not_allowed"
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 0
    finally:
        db.close()


def test_expired_authorization_is_denied_and_marked_expired():
    db, tenant, run_id, row = _setup(max_requests=3)
    try:
        db.execute(
            "UPDATE model_call_authorizations SET expires_at=now() - interval '1 minute' WHERE id=?",
            (row["id"],),
        )
        db.commit()
        call_control.install_call_context(row)
        with pytest.raises(call_control.ModelCallDenied) as denied:
            call_control.claim_model_request("late")
        assert denied.value.code == "expired"
        status = db.execute(
            "SELECT status FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert status["status"] == "expired"
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 0
    finally:
        db.close()


def test_authorization_is_reused_on_resume():
    db, tenant, run_id, row = _setup(max_requests=3)
    try:
        call_control.install_call_context(row)
        first = call_control.claim_model_request("one")
        assert first is not None
        first.finish("completed")
        again = call_control.ensure_run_authorization(
            db, tenant_id=tenant, user_id=None, run_id=run_id, conversation_id=None,
            limits={"max_requests": 100},
        )
        assert again["id"] == row["id"]
        assert int(again["max_requests"]) == 3
        assert int(again["used_requests"]) == 1
    finally:
        db.close()


def test_http_error_retry_claims_each_attempt_and_completes(monkeypatch):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            return httpx.Response(500, json={"error": "upstream"})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            "model": "m",
        })

    monkeypatch.setattr("services.model_gateway.client.time.sleep", lambda *_: None)
    db, tenant, run_id, row = _setup(max_requests=5)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=2,
            transport=httpx.MockTransport(handler),
        )
        result = client.complete([{"role": "user", "content": "hi"}])
        assert result.text == "hello"
        assert calls == 3
        rows = db.execute(
            "SELECT status,count(*) AS n FROM model_call_requests WHERE authorization_id=? "
            "GROUP BY status ORDER BY status", (row["id"],),
        ).fetchall()
        assert {item["status"]: item["n"] for item in rows} == {"completed": 1, "failed": 2}
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 3
    finally:
        db.close()


def test_quota_exhaustion_prevents_the_next_http_attempt(monkeypatch):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(500, json={"error": "upstream"})

    monkeypatch.setattr("services.model_gateway.client.time.sleep", lambda *_: None)
    db, tenant, run_id, row = _setup(max_requests=2)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=5,
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(call_control.ModelCallDenied) as denied:
            client.complete([{"role": "user", "content": "hi"}])
        assert denied.value.code == "quota_exhausted"
        assert calls == 2  # the third claim is refused before any socket is opened
    finally:
        db.close()


def test_timeout_is_unknown_and_not_retried_or_refunded(monkeypatch):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("read timed out", request=request)

    monkeypatch.setattr("services.model_gateway.client.time.sleep", lambda *_: None)
    db, tenant, run_id, row = _setup(max_requests=3)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=0,
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(RuntimeError):
            client.complete([{"role": "user", "content": "hi"}])
        assert calls == 1
        claims = db.execute(
            "SELECT status,reason FROM model_call_requests WHERE authorization_id=?",
            (row["id"],),
        ).fetchall()
        assert len(claims) == 1
        assert claims[0]["status"] == "unknown"
        assert "timed out" in claims[0]["reason"] or "timeout" in claims[0]["reason"].lower()
        usage = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert usage["used_requests"] == 1
    finally:
        db.close()


def test_r04_lost_response_blocks_retry_fallback_and_memory_after_restart(monkeypatch):
    """After a request may have landed, a restarted gateway must not send it again."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("response lost after the request was sent", request=request)

    monkeypatch.setattr("services.model_gateway.client.time.sleep", lambda *_: None)
    db, tenant, run_id, row = _setup(max_requests=5, allow_fallback=True)
    try:
        call_control.install_call_context(row)
        primary = OpenAIChatClient(
            "http://gateway.test/v1", "k", "primary", max_retries=2,
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(call_control.ModelCallDenied) as denied:
            primary.complete([{"role": "user", "content": "hi"}])
        assert denied.value.code == "unknown_outcome"
        assert calls == 1

        # A fresh process reads the authorization again; it is still the same
        # run's grant, not a new allowance or a different request key.
        fresh = db.execute(
            "SELECT * FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert fresh is not None
        call_control.install_call_context(fresh)
        backup_calls = 0

        def backup_handler(request: httpx.Request) -> httpx.Response:
            nonlocal backup_calls
            backup_calls += 1
            return httpx.Response(200, json={
                "choices": [{"message": {"content": "must not happen"}}],
                "model": "backup",
            })

        fallback = FallbackChatClient([
            OpenAIChatClient(
                "http://gateway.test/v1", "k", "primary", max_retries=2,
                transport=httpx.MockTransport(handler),
            ),
            OpenAIChatClient(
                "http://gateway.test/v1", "k", "backup", max_retries=0,
                transport=httpx.MockTransport(backup_handler),
            ),
        ])
        with pytest.raises(call_control.ModelCallDenied) as denied_again:
            fallback.complete([{"role": "user", "content": "hi"}])
        assert denied_again.value.code == "unknown_outcome"
        assert calls == 1 and backup_calls == 0

        call_control.clear_call_context()
        call_control.install_call_context(fresh, purpose="memory")
        with pytest.raises(call_control.ModelCallDenied) as denied_memory:
            call_control.claim_model_request("memory:after-unknown", model="primary")
        assert denied_memory.value.code == "unknown_outcome"
        assert calls == 1 and backup_calls == 0

        auth = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert auth["used_requests"] == 1
        claims = db.execute(
            "SELECT status,reason FROM model_call_requests WHERE authorization_id=? ORDER BY created_at",
            (row["id"],),
        ).fetchall()
        assert [item["status"] for item in claims].count("unknown") == 1
        assert "unknown_outcome" in [item["reason"] for item in claims]
        summary = call_control.run_model_call_summary(db, tenant, run_id)
        authorization = summary["authorizations"][0]
        assert authorization["used_requests"] == 1
        assert authorization["remaining_requests"] == 4
        assert authorization["unresolved_unknown_requests"] == 1
        assert authorization["paused_for_unknown"] is True
    finally:
        call_control.clear_call_context()
        db.close()


def test_r04_read_error_after_request_is_unknown_and_not_retried():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadError("response was lost", request=request)

    db, tenant, run_id, row = _setup(max_requests=2)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=2,
            transport=httpx.MockTransport(handler),
        )
        with pytest.raises(call_control.ModelCallDenied) as denied:
            client.complete([{"role": "user", "content": "hi"}])
        assert denied.value.code == "unknown_outcome"
        assert calls == 1
        statuses = [
            item["status"] for item in db.execute(
                "SELECT status FROM model_call_requests WHERE authorization_id=?", (row["id"],),
            ).fetchall()
        ]
        assert statuses.count("unknown") == 1
        assert db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()["used_requests"] == 1
    finally:
        call_control.clear_call_context()
        db.close()


def test_fallback_is_blocked_unless_the_authorization_allows_it():
    db, tenant, run_id, row = _setup(max_requests=3, allow_fallback=False)
    try:
        call_control.install_call_context(row)
        first = _FakeClient("primary", RuntimeError("upstream down"))
        second = _FakeClient("backup", text="from backup")
        fallback = FallbackChatClient([first, second])
        with pytest.raises(RuntimeError, match="fallback is not allowed"):
            fallback.complete([{"role": "user", "content": "hi"}])
        assert first.calls == 1
        assert second.calls == 0  # no second provider was contacted

        # Now an authorization that explicitly permits fallback.
        row2 = db.execute(
            "UPDATE model_call_authorizations SET allow_fallback=true WHERE id=? RETURNING *",
            (row["id"],),
        ).fetchone()
        db.commit()
        call_control.install_call_context(row2)
        result = fallback.complete([{"role": "user", "content": "hi"}])
        assert result.text == "from backup"
        assert second.calls == 1
    finally:
        db.close()


def test_fallback_attempt_consumes_the_same_quota():
    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "upstream"})

    def succeeding(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok"}}],
            "model": "backup",
        })

    db, tenant, run_id, row = _setup(max_requests=1, allow_fallback=True)
    try:
        call_control.install_call_context(row)
        primary = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=0,
            transport=httpx.MockTransport(failing),
        )
        backup = OpenAIChatClient(
            "http://gateway.test/v1", "k", "backup", max_retries=0,
            transport=httpx.MockTransport(succeeding),
        )
        with pytest.raises(call_control.ModelCallDenied) as denied:
            FallbackChatClient([primary, backup]).complete([{"role": "user", "content": "hi"}])
        assert denied.value.code == "quota_exhausted"
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 1
    finally:
        db.close()


def test_run_model_calls_endpoint_exposes_authorization_and_usage():
    from fastapi.testclient import TestClient

    import conftest
    from services.api.main import app

    account = conftest.register_account("Model Call Ledger")
    tenant = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant)
    try:
        agent_id = conftest.seed_agent(db, tenant, user_id)
        run_id = conftest.seed_root_run(db, tenant, user_id, agent_id)
        row = call_control.ensure_run_authorization(
            db, tenant_id=tenant, user_id=user_id, run_id=run_id, conversation_id=None,
            limits={"max_requests": 2, "allowed_purposes": ["answer"], "ttl_seconds": 120},
        )
        call_control.install_call_context(row)
        claim = call_control.claim_model_request("answer:1", model="m")
        assert claim is not None
        claim.finish("completed")
        db.execute(
            "INSERT INTO model_usage(id,tenant_id,purpose,model,provider,prompt_tokens,"
            "completion_tokens,status,run_id,cost_status) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), tenant, "answer", "m", "test", 12, 4, "ok", run_id, "unknown"),
        )
        db.commit()
        with TestClient(app) as client:
            response = client.get(
                f"/api/runs/{run_id}/model-calls",
                headers={"Authorization": f"Bearer {account['access_token']}"},
            )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["run_id"] == run_id
        authorization = body["authorizations"][0]
        assert authorization["max_requests"] == 2
        assert authorization["used_requests"] == 1
        assert authorization["allowed_purposes"] == ["answer"]
        assert authorization["requests"][0]["status"] == "completed"
        assert body["usage"][0]["purpose"] == "answer"
        assert body["usage"][0]["prompt_tokens"] == 12
        assert body["usage"][0]["unknown_cost"] is True
        assert body["usage"][0]["cost_usd"] is None
    finally:
        call_control.clear_call_context()
        db.close()


def test_m01_greeting_with_one_call_budget_skips_background_memory(monkeypatch):
    """One external request only: the answer spends the budget, memory records a skip."""
    import time

    from fastapi.testclient import TestClient

    import conftest
    import services.model_gateway.client as model_client
    from services.api.main import app

    outbound = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal outbound
        outbound += 1
        import json as _stream_json

        deltas = [
            {"choices": [{"delta": {"role": "assistant"}}], "model": "mock-chat"},
            {"choices": [{"delta": {"content": "你好！"}}], "model": "mock-chat"},
            {
                "choices": [{"delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3},
                "model": "mock-chat",
            },
        ]
        body = "".join(f"data: {_stream_json.dumps(chunk)}\n\n" for chunk in deltas) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    monkeypatch.setenv("IPX_AGENT_MEMORY_AUTO_EXTRACT", "true")
    client = OpenAIChatClient(
        "http://gateway.test/v1", "k", "mock-chat", max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    from services.api.routers import agent as agent_router

    monkeypatch.setattr(agent_router, "get_chat_client", lambda: client)
    monkeypatch.setattr(model_client, "get_chat_client", lambda: client)

    account = conftest.register_account("Single Grant Tenant")
    tenant = account["user"]["tenant_id"]
    db = database.connect(tenant)
    try:
        with TestClient(app) as http:
            response = http.post(
                "/api/agent/chat",
                headers={"Authorization": f"Bearer {account['access_token']}"},
                json={
                    "question": "你好",
                    "call_limits": {
                        "max_requests": 1,
                        "allowed_purposes": ["answer", "planner", "memory", "tool"],
                        "ttl_seconds": 300,
                        "allow_fallback": False,
                    },
                    "memory_extraction": True,
                },
            )
            assert response.status_code == 200, response.text
            body = response.json()
            run_id = body["run_id"]
            assert body["status"] == "completed"
            assert body["answer"] == "你好！"

            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                db.commit()  # see rows committed by the background thread
                denied = db.execute(
                    "SELECT count(*) AS n FROM model_call_requests WHERE authorization_id="
                    "(SELECT id FROM model_call_authorizations WHERE run_id=? LIMIT 1) "
                    "AND status='denied'", (run_id,),
                ).fetchone()["n"]
                if denied:
                    break
                time.sleep(0.1)

        assert outbound == 1, "the second model attempt must be refused before any network call"
        claims = db.execute(
            "SELECT r.status, r.reason, r.purpose FROM model_call_requests r "
            "JOIN model_call_authorizations a ON a.id=r.authorization_id "
            "WHERE a.run_id=? ORDER BY r.created_at", (run_id,),
        ).fetchall()
        assert [(row["status"], row["reason"]) for row in claims] == [
            ("completed", ""), ("denied", "quota_exhausted"),
        ]
        assert claims[1]["purpose"] == "memory"
        auth = db.execute(
            "SELECT used_requests, max_requests, status FROM model_call_authorizations WHERE run_id=?",
            (run_id,),
        ).fetchone()
        assert auth["used_requests"] == 1 and auth["max_requests"] == 1
        # The completed answer still carries its authorization on the run event.
        event = db.execute(
            "SELECT payload FROM run_events WHERE run_id=? AND event_type='execution.run.started' ORDER BY sequence LIMIT 1",
            (run_id,),
        ).fetchone()
        assert event is not None
        import json as _json
        payload = event["payload"] if isinstance(event["payload"], dict) else _json.loads(event["payload"])
        assert payload.get("model_call_limit") == 1
        assert payload.get("model_authorization_id")
    finally:
        db.close()


def test_model_connection_check_is_local_and_real_test_makes_exactly_one_call(monkeypatch):
    """Config mode never calls a model; inference mode calls once with retries=0."""
    from fastapi.testclient import TestClient

    import conftest
    import services.model_gateway.client as gateway
    from services.api.main import app

    account = conftest.register_account("Model Connection Test Tenant")
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    calls = 0
    captured: dict = {}

    class _FakeClient:
        model = "fake-chat"

        def complete(self, messages, **kwargs):
            nonlocal calls
            calls += 1
            return ChatResult(
                text="OK", model="fake-chat", prompt_tokens=5, completion_tokens=1, latency_ms=7,
            )

    def fake_profile_client(db, tenant, profile_id, *, timeout=None, max_retries=None):
        captured["profile_id"] = profile_id
        captured["max_retries"] = max_retries
        return _FakeClient()

    with TestClient(app) as http:
        provider = http.post("/api/model-providers", headers=headers, json={
            "name": "Connection Check Provider",
            "kind": "openai-compatible",
            "base_url": "http://model.test/v1",
            "auth_ref": "",
        })
        assert provider.status_code == 201, provider.text
        provider_id = provider.json()["id"]
        profile = http.post(f"/api/model-providers/{provider_id}/profiles", headers=headers, json={
            "name": "Connection Check Profile", "model": "fake-chat",
        })
        assert profile.status_code == 201, profile.text
        profile_id = profile.json()["id"]

        monkeypatch.setattr(gateway, "profile_client", fake_profile_client)

        local = http.post(
            f"/api/model-profiles/{profile_id}/test-connection", headers=headers, json={"mode": "config"},
        )
        assert local.status_code == 200, local.text
        assert local.json()["ok"] is True
        assert calls == 0, "config check must not send an inference request"
        assert local.json()["mode"] == "config"
        assert local.json()["checks"]

        real = http.post(
            f"/api/model-profiles/{profile_id}/test-connection", headers=headers,
            json={"mode": "inference"},
        )
        assert real.status_code == 200, real.text
        body = real.json()
        assert body["ok"] is True
        assert calls == 1
        assert captured["max_retries"] == 0
        assert body["max_requests"] == 1
        assert body["memory_extraction"] is False
        assert body["retries"] == 0
        assert "已调用 1 次" in body["message"] and "记忆提取已跳过" in body["message"]
        assert body["reply"] == "OK" and body["prompt_tokens"] == 5

        disabled = http.patch(
            f"/api/model-profiles/{profile_id}", headers=headers, json={"enabled": False},
        )
        assert disabled.status_code == 200, disabled.text
        refused = http.post(
            f"/api/model-profiles/{profile_id}/test-connection", headers=headers,
            json={"mode": "inference"},
        )
        assert refused.status_code == 200, refused.text
        assert refused.json()["ok"] is False
        assert calls == 1, "a disabled profile must not send an inference request"


def test_m03_disabled_explicit_model_is_refused_without_any_fallback_call(monkeypatch):
    """After a chosen profile is disabled, the run fails loudly and never uses another model."""
    from fastapi.testclient import TestClient

    import conftest
    from services.api.main import app
    from services.api.routers import agent as agent_router

    outbound = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal outbound
        outbound += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "should not happen"}}]})

    fake = OpenAIChatClient(
        "http://gateway.test/v1", "k", "fallback-model", max_retries=0,
        transport=httpx.MockTransport(handler),
    )
    monkeypatch.setattr(agent_router, "get_chat_client", lambda: fake)

    account = conftest.register_account("Disabled Explicit Model Tenant")
    tenant = account["user"]["tenant_id"]
    headers = {"Authorization": f"Bearer {account['access_token']}"}
    with TestClient(app) as http:
        provider = http.post("/api/model-providers", headers=headers, json={
            "name": "M03 Provider", "kind": "openai-compatible",
            "base_url": "http://gateway.test/v1", "auth_ref": "",
        })
        assert provider.status_code == 201, provider.text
        profile = http.post(
            f"/api/model-providers/{provider.json()['id']}/profiles", headers=headers,
            json={"name": "M03 Profile", "model": "chosen-model"},
        )
        assert profile.status_code == 201, profile.text
        profile_id = profile.json()["id"]
        disabled = http.patch(
            f"/api/model-profiles/{profile_id}", headers=headers, json={"enabled": False},
        )
        assert disabled.status_code == 200, disabled.text

        response = http.post(
            "/api/agent/chat", headers=headers,
            json={"question": "你好", "model_profile_id": profile_id},
        )
        assert response.status_code == 400, response.text
        assert "该模型已停用" in response.text

    assert outbound == 0, "a disabled explicit model must never fall back to another paid model"
    db = database.connect(tenant)
    try:
        auths = db.execute(
            "SELECT count(*) AS n FROM model_call_authorizations WHERE tenant_id=?", (tenant,),
        ).fetchone()["n"]
        assert auths == 0
    finally:
        db.close()


def test_m04_stream_disconnect_is_recorded_as_unknown_and_never_retried():
    """A broken SSE stream keeps its claimed slot; the client does not silently start again."""
    import asyncio

    calls = 0

    class _BrokenStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
            raise httpx.ReadError("connection dropped")

        async def aclose(self):
            return None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=_BrokenStream())

    db, tenant, run_id, row = _setup(max_requests=2)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=2,
            transport=httpx.MockTransport(handler),
        )

        async def consume():
            return [chunk async for chunk in client.stream([{"role": "user", "content": "hi"}])]

        with pytest.raises(httpx.ReadError):
            asyncio.run(consume())

        assert calls == 1, "a broken stream is not retried automatically"
        claims = db.execute(
            "SELECT status FROM model_call_requests WHERE authorization_id=?", (row["id"],),
        ).fetchall()
        assert [item["status"] for item in claims] == ["unknown"]
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 1, "a request that may have reached the model is not refunded"
    finally:
        db.close()


def test_stream_that_ends_without_done_or_finish_reason_is_failed_not_completed():
    """A clean EOF with only partial deltas is a cut stream, not an answer."""
    calls = 0
    partial = 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=partial.encode(), headers={"content-type": "text/event-stream"})

    db, tenant, run_id, row = _setup(max_requests=1)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=2,
            transport=httpx.MockTransport(handler),
        )

        async def consume():
            return [chunk async for chunk in client.stream([{"role": "user", "content": "hi"}])]

        with pytest.raises(RuntimeError, match="stream ended before completion"):
            asyncio.run(consume())

        assert calls == 1, "an interrupted stream must not be retried automatically"
        claims = db.execute(
            "SELECT status FROM model_call_requests WHERE authorization_id=?", (row["id"],),
        ).fetchall()
        assert [item["status"] for item in claims] == ["failed"]
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 1, "the spent call remains consumed"
    finally:
        db.close()


def test_rate_limit_retry_consumes_the_shared_authorization_and_records_each_attempt(monkeypatch):
    """HTTP 429 is retried only while the same authorization still has quota."""
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, json={"error": "upstream rate limit"})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "ok after limit"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 2},
            "model": "m",
        })

    monkeypatch.setattr("services.model_gateway.client.time.sleep", lambda *_: None)
    db, tenant, run_id, row = _setup(max_requests=3)
    try:
        call_control.install_call_context(row)
        client = OpenAIChatClient(
            "http://gateway.test/v1", "k", "m", max_retries=2,
            transport=httpx.MockTransport(handler),
        )
        result = client.complete([{"role": "user", "content": "hi"}])
        assert result.text == "ok after limit"
        assert calls == 2
        statuses = db.execute(
            "SELECT status FROM model_call_requests WHERE authorization_id=? ORDER BY created_at",
            (row["id"],),
        ).fetchall()
        assert [item["status"] for item in statuses] == ["failed", "completed"]
        used = db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()
        assert used["used_requests"] == 2
    finally:
        db.close()


def test_r04_real_process_restart_after_timeout_never_reaches_the_provider_again():
    """The same guard holds when the first attempt ends in a distinct OS process."""
    import json
    import os
    import subprocess
    import sys
    import textwrap
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path

    seen: list[str] = []

    class SlowProvider(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - BaseHTTPRequestHandler API
            size = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(size)
            seen.append(self.path)
            # The provider has received the whole request. Let the client time
            # out before answering, so the outcome is genuinely unknown.
            time.sleep(0.8)
            try:
                body = b'{"choices":[{"message":{"content":"late"}}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowProvider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}/v1"
    db, tenant, _run_id, row = _setup(max_requests=5, allow_fallback=True)
    script = textwrap.dedent(
        """
        import json
        import os

        from services.api import database
        from services.model_gateway import call_control
        from services.model_gateway.client import (
            FallbackChatClient,
            OpenAIChatClient,
        )

        db = database.connect(os.environ["IPX_R04_TENANT"])
        try:
            row = db.execute(
                "SELECT * FROM model_call_authorizations WHERE id=?",
                (os.environ["IPX_R04_AUTH_ID"],),
            ).fetchone()
            assert row is not None
            call_control.install_call_context(row)

            def client(model):
                return OpenAIChatClient(
                    os.environ["IPX_R04_BASE_URL"], "r04-test-key", model,
                    timeout=0.25, max_retries=2,
                )

            chat = (
                FallbackChatClient([client("primary"), client("backup")])
                if os.environ.get("IPX_R04_FALLBACK") == "1"
                else client("primary")
            )
            try:
                chat.complete([{"role": "user", "content": "R04 real process restart"}])
            except call_control.ModelCallDenied as error:
                complete_error = error.code
            else:
                raise SystemExit("expected unknown_outcome to stop the call")

            call_control.clear_call_context()
            call_control.install_call_context(row, purpose="memory")
            try:
                call_control.claim_model_request(
                    f"memory:after-unknown:{os.getpid()}", model="primary",
                )
            except call_control.ModelCallDenied as error:
                memory_error = error.code
            else:
                memory_error = None
            print(json.dumps({"complete": complete_error, "memory": memory_error}))
        finally:
            call_control.clear_call_context()
            db.close()
        """
    )
    root = Path(__file__).resolve().parents[1]
    env = {
        key: value for key, value in os.environ.items()
        if "proxy" not in key.lower()
    }
    env.update({
        "IPX_R04_TENANT": tenant,
        "IPX_R04_AUTH_ID": str(row["id"]),
        "IPX_R04_BASE_URL": base_url,
    })
    try:
        first = subprocess.run(
            [sys.executable, "-c", script], cwd=root, env=env,
            capture_output=True, text=True, timeout=30,
        )
        assert first.returncode == 0, first.stderr
        first_result = json.loads(first.stdout.strip().splitlines()[-1])
        assert first_result == {"complete": "unknown_outcome", "memory": "unknown_outcome"}
        assert len(seen) == 1, "the first process sends exactly one provider request"

        # A brand-new interpreter/process reads the persisted authorization.
        # It must not retry the primary, switch to the backup or add memory.
        second_env = {**env, "IPX_R04_FALLBACK": "1"}
        second = subprocess.run(
            [sys.executable, "-c", script], cwd=root, env=second_env,
            capture_output=True, text=True, timeout=30,
        )
        assert second.returncode == 0, second.stderr
        second_result = json.loads(second.stdout.strip().splitlines()[-1])
        assert second_result == {"complete": "unknown_outcome", "memory": "unknown_outcome"}
        assert len(seen) == 1, "the restarted process makes no provider request"

        statuses = [
            item["status"] for item in db.execute(
                "SELECT status FROM model_call_requests WHERE authorization_id=?",
                (row["id"],),
            ).fetchall()
        ]
        assert statuses.count("unknown") == 1
        assert statuses.count("denied") >= 2
        assert db.execute(
            "SELECT used_requests FROM model_call_authorizations WHERE id=?", (row["id"],),
        ).fetchone()["used_requests"] == 1
    finally:
        db.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
