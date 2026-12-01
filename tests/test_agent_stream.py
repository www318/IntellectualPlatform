"""Streaming Agent runs: the SSE contract the workbench depends on.

The blocking endpoint is covered elsewhere; these tests pin down the *stream*:
which events arrive, in which order, and what happens when the run cannot
finish.
"""
from __future__ import annotations

import json


def parse_events(text: str) -> list[tuple[str, dict]]:
    """Parse an SSE body into ``(event name, payload)`` pairs."""
    events: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        name = None
        data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[len("event:"):].strip()
            elif line.startswith("data:"):
                data = line[len("data:"):].strip()
        if name and data:
            events.append((name, json.loads(data)))
    return events


def _account(client, email: str = "stream@example.test") -> tuple[dict, str]:
    from conftest import register_account

    account = register_account(tenant_name="Stream Tenant", name="Stream User", email=email)
    return account, account["access_token"]


def test_stream_reports_the_plan_the_steps_and_the_answer_in_order():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        _, token = _account(client)
        bearer = {"Authorization": f"Bearer {token}"}
        created = client.post("/api/knowledge-bases", headers=bearer, json={"name": "Handbook", "description": ""})
        kb_id = created.json()["id"]

        response = client.post(
            f"/api/knowledge-bases/{kb_id}/agent/stream",
            headers=bearer,
            json={"question": "How is deployment done?"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")

        events = parse_events(response.text)
        names = [name for name, _ in events]
        # The plan is announced before any step runs, and the answer arrives
        # after the steps: a client that renders them in order shows real
        # progress instead of one long spinner.
        assert names[0] == "run"
        assert "plan" in names
        assert names.index("plan") < names.index("step_started")
        assert names.index("step_started") < names.index("step_finished")
        assert names.index("step_finished") < names.index("answer")
        assert names[-1] == "done"

        payloads = {name: payload for name, payload in events}
        assert payloads["run"]["conversation_id"]
        assert payloads["plan"]["steps"], "the plan must name at least one step"
        assert payloads["step_started"]["tool"]
        assert payloads["step_finished"]["status"] in {"completed", "failed", "skipped"}
        assert isinstance(payloads["answer"]["citations"], list)
        assert payloads["done"]["status"] == "completed"


def test_stream_continues_the_conversation_it_was_given():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        _, token = _account(client, email="stream-continue@example.test")
        bearer = {"Authorization": f"Bearer {token}"}
        kb_id = client.post("/api/knowledge-bases", headers=bearer, json={"name": "Notes", "description": ""}).json()["id"]

        first = client.post(
            f"/api/knowledge-bases/{kb_id}/agent/stream",
            headers=bearer,
            json={"question": "What is the deployment process?"},
        )
        conversation_id = dict(parse_events(first.text))["run"]["conversation_id"]

        second = client.post(
            f"/api/knowledge-bases/{kb_id}/agent/stream",
            headers=bearer,
            json={"question": "And what must be verified?", "conversation_id": conversation_id},
        )
        events = parse_events(second.text)
        assert dict(events)["run"]["conversation_id"] == conversation_id

        # Both turns belong to one conversation, and the sidebar sees it.
        messages = client.get(f"/api/agent/conversations/{conversation_id}", headers=bearer).json()["messages"]
        assert [message["role"] for message in messages] == ["user", "assistant", "user", "assistant"]

        listed = client.get("/api/agent/conversations", headers=bearer).json()
        assert conversation_id in [item["id"] for item in listed]


def test_stream_reports_an_error_instead_of_failing_the_response():
    """A missing knowledge base is a stream-level error, not a broken connection."""
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        _, token = _account(client, email="stream-error@example.test")
        bearer = {"Authorization": f"Bearer {token}"}

        response = client.post(
            "/api/knowledge-bases/00000000-0000-0000-0000-000000000000/agent/stream",
            headers=bearer,
            json={"question": "Anything at all?"},
        )
        assert response.status_code == 200
        events = parse_events(response.text)
        assert events, "the stream must end with an error event, not silence"
        assert events[-1][0] == "error"
        assert events[-1][1]["detail"]


def test_execute_plan_reports_each_step_to_the_event_sink():
    """The sink sees a start and a finish per step, in execution order."""
    import asyncio

    from services.agent_runtime.orchestrator import Plan, PlanStep, execute_plan

    async def executor(step, arguments):
        return {"tool": step.tool}

    plan = Plan(
        steps=[
            PlanStep(step_id="s1", tool="first", arguments={}),
            PlanStep(step_id="s2", tool="second", arguments={}, depends_on=["s1"]),
        ],
        question="q",
    )

    seen: list[dict] = []

    async def sink(event: dict) -> None:
        seen.append(event)

    outcomes = asyncio.run(execute_plan(plan, executor, on_event=sink))

    assert [outcome.status for outcome in outcomes] == ["completed", "completed"]
    assert [event["type"] for event in seen] == [
        "step_started", "step_finished", "step_started", "step_finished",
    ]
    assert [event["step_id"] for event in seen] == ["s1", "s1", "s2", "s2"]
    assert seen[1]["status"] == "completed"
    assert seen[1]["tool"] == "first"


def test_execute_plan_still_works_without_an_event_sink():
    """The blocking path must not change because the streaming path was added."""
    import asyncio

    from services.agent_runtime.orchestrator import Plan, PlanStep, execute_plan

    async def executor(step, arguments):
        return {"tool": step.tool}

    plan = Plan(steps=[PlanStep(step_id="s1", tool="first", arguments={})], question="q")
    outcomes = asyncio.run(execute_plan(plan, executor))
    assert [outcome.status for outcome in outcomes] == ["completed"]


SERVER_TEMPLATE = '''
import asyncio, sys
sys.path.insert(0, {root!r})

from services.api.main import app
from services.api.routers import agent_stream


async def fake_run(kb_id, body, auth, db, on_event=None, **kwargs):
    """A run that announces its plan, then keeps working for a while."""
    await on_event({{"type": "run", "run_id": "r1", "conversation_id": "c1", "status": "running"}})
    await on_event({{"type": "plan", "steps": [{{"step_id": "s1", "tool": "knowledge_search"}}]}})
    await asyncio.sleep(2.0)
    await on_event({{"type": "step_finished", "step_id": "s1", "tool": "knowledge_search",
                     "status": "completed", "duration_ms": 2000}})
    await on_event({{"type": "answer", "answer": "done", "citations": []}})
    await on_event({{"type": "done", "run_id": "r1", "status": "completed"}})
    return {{}}


agent_stream.execute_agent_run = fake_run

import uvicorn
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error")
'''


def test_the_api_does_not_use_the_middleware_that_buffers_responses():
    """The API must not buffer response bodies.

    Starlette's ``BaseHTTPMiddleware`` (``@app.middleware("http")``) reads the
    downstream body into memory before forwarding it, which turns a streaming
    response into one long answer at the end. Whether it buffers depends on the
    Starlette version, so the guard is written against the middleware stack
    itself rather than against the observed behaviour.
    """
    from starlette.middleware.base import BaseHTTPMiddleware

    from services.api.main import app

    buffering = [middleware for middleware in app.user_middleware if isinstance(middleware, BaseHTTPMiddleware)]
    assert not buffering, f"BaseHTTPMiddleware buffers streaming responses: {buffering}"


def test_stream_delivers_events_before_the_run_finishes(tmp_path):
    """The whole point of the endpoint: the client sees progress while the run continues.

    A buffered response would still contain the right frames, so the assertion
    here is about *when* they arrive: the plan must reach the client long
    before the run is over.
    """
    import os
    import socket
    import subprocess
    import sys
    import time
    from pathlib import Path

    import httpx

    from conftest import issue_token

    root = Path(__file__).resolve().parents[1]
    script = tmp_path / "stream_server.py"
    script.write_text(SERVER_TEMPLATE.format(root=str(root)), encoding="utf-8")

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    server = subprocess.Popen(
        [sys.executable, str(script), str(port)],
        cwd=str(root),
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                httpx.get(f"{base}/api/health", timeout=2.0)
                break
            except Exception:
                if server.poll() is not None:
                    raise AssertionError(f"server exited early: {server.stdout.read().decode()[-2000:]}")
                time.sleep(0.3)
        else:
            raise AssertionError("the stream server did not come up")

        token = issue_token("user-stream", "tenant-stream")
        started = time.time()
        arrivals: list[float] = []
        with httpx.stream(
            "POST",
            f"{base}/api/knowledge-bases/kb-stream/agent/stream",
            headers={"Authorization": f"Bearer {token}"},
            json={"question": "Does this arrive early?"},
            timeout=30.0,
        ) as response:
            assert response.status_code == 200
            for _ in response.iter_bytes():
                arrivals.append(time.time() - started)

        assert len(arrivals) >= 2, "the stream must arrive in more than one piece"
        # The first frames land long before the slow run finishes.
        assert arrivals[0] < 1.5, f"the first frame was late: {arrivals}"
        assert arrivals[-1] - arrivals[0] > 1.0, (
            f"every frame arrived at once, so nothing was streamed live: {arrivals}"
        )
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()



# --------------------------------------------------------------------------
# Token level streaming
# --------------------------------------------------------------------------


def test_openai_client_streams_token_deltas():
    """The OpenAI-compatible client turns a streamed response into deltas."""
    import asyncio
    import json

    import httpx

    from services.model_gateway.client import OpenAIChatClient

    pieces = ["根据公司年假制度", "，正式员工每年享有 ", "20 天带薪年假。"]
    body = "".join(
        f"data: {json.dumps({'model': 'fake-model', 'choices': [{'delta': {'content': piece}}]})}\n\n"
        for piece in pieces
    ) + "data: [DONE]\n\n"

    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    client = OpenAIChatClient("http://model.invalid/v1", "key", "fake-model", transport=httpx.MockTransport(handler))
    stats: dict = {}

    async def collect():
        return [chunk async for chunk in client.stream([{"role": "user", "content": "年假?"}], stats=stats)]

    assert asyncio.run(collect()) == pieces
    assert seen["stream"] is True, "the model gateway must be asked for a streamed response"
    assert stats["model"] == "fake-model"


def test_fallback_client_hands_over_when_the_first_provider_fails():
    """A provider that dies before saying anything lets the next one answer."""
    import asyncio

    from services.model_gateway.client import FallbackChatClient

    class Dead:
        model = "dead"

        def complete(self, messages, **kwargs):  # pragma: no cover - never reached
            raise AssertionError("complete() must not be used by the streaming path")

        async def stream(self, messages, *, temperature=0.2, max_tokens=800, stats=None):
            raise RuntimeError("provider is down")
            yield ""  # pragma: no cover - makes this an async generator

    class Alive:
        model = "alive"

        def complete(self, messages, **kwargs):  # pragma: no cover - never reached
            raise AssertionError("complete() must not be used by the streaming path")

        async def stream(self, messages, *, temperature=0.2, max_tokens=800, stats=None):
            yield "答案"

    async def collect():
        client = FallbackChatClient([Dead(), Alive()])
        return [chunk async for chunk in client.stream([{"role": "user", "content": "q"}])]

    assert asyncio.run(collect()) == ["答案"]


def test_stream_answer_publishes_deltas_and_returns_the_final_text():
    """The answer is published while it is written, and returned whole."""
    import asyncio

    from services.model_gateway.answer import stream_answer

    class FakeClient:
        model = "fake-model"

        def complete(self, messages, **kwargs):  # pragma: no cover - never reached
            raise AssertionError("the streaming path must not call complete()")

        async def stream(self, messages, *, temperature=0.2, max_tokens=800, stats=None):
            for piece in ["根据", "公司年假制度", "，每年 20 天。"]:
                yield piece
            if stats is not None:
                stats.update({"model": "fake-model", "prompt_tokens": 30, "completion_tokens": 12, "latency_ms": 7})

    published: list[str] = []

    async def on_delta(text: str) -> None:
        published.append(text)

    async def run():
        return await stream_answer(
            None, "tenant", "年假怎么算？",
            [{"filename": "leave.txt", "text": "每年 20 天带薪年假", "version": 1}],
            client=FakeClient(), on_delta=on_delta,
        )

    result = asyncio.run(run())
    assert published == ["根据", "公司年假制度", "，每年 20 天。"]
    assert result["answer"] == "根据公司年假制度，每年 20 天。"
    assert result["mode"] == "llm"
    assert result["citations"][0]["citation_index"] == 1


def test_stream_answer_falls_back_when_the_provider_fails_immediately():
    """Nothing was written yet, so the extractive answer can still be used."""
    import asyncio

    from services.model_gateway.answer import stream_answer

    class DeadClient:
        model = "dead"

        def complete(self, messages, **kwargs):  # pragma: no cover - never reached
            raise AssertionError("the streaming path must not call complete()")

        async def stream(self, messages, *, temperature=0.2, max_tokens=800, stats=None):
            raise RuntimeError("provider is down")
            yield ""  # pragma: no cover - makes this an async generator

    published: list[str] = []

    async def on_delta(text: str) -> None:
        published.append(text)

    async def run():
        return await stream_answer(
            None, "tenant", "年假怎么算？",
            [{"filename": "leave.txt", "text": "每年 20 天带薪年假", "version": 1}],
            client=DeadClient(), on_delta=on_delta,
        )

    result = asyncio.run(run())
    assert result["mode"] == "extractive"
    assert published and published[0] == result["answer"]


def test_stream_emits_answer_deltas(monkeypatch):
    """The run streams the answer token by token, then sends the final one."""
    import uuid

    from fastapi.testclient import TestClient
    from services.api import database
    from services.api.main import app
    from services.model_gateway import answer as answer_module

    class FakeClient:
        model = "fake-model"

        def complete(self, messages, **kwargs):  # pragma: no cover - never reached
            raise AssertionError("the streaming path must not call complete()")

        async def stream(self, messages, *, temperature=0.2, max_tokens=800, stats=None):
            for piece in ["根据公司年假制度", "，正式员工每年享有 20 天带薪年假。"]:
                yield piece
            if stats is not None:
                stats.update({"model": "fake-model", "prompt_tokens": 20, "completion_tokens": 14})

    monkeypatch.setattr(answer_module, "get_chat_client", lambda: FakeClient())

    database.initialize()
    db = database.connect()
    tenant, user, kb, doc = (str(uuid.uuid4()) for _ in range(4))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Delta Tenant', ?)", (tenant, tenant))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'delta@example.test','Delta User','hash')", (user, tenant))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Delta Knowledge',?)", (kb, tenant, user))
    database.seed_agent_platform(db, tenant, user)
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
        "VALUES(?,?,?,'leave.txt','text/plain','Annual leave policy grants twenty paid days per year.',65,'indexed',?)",
        (doc, tenant, kb, user),
    )
    db.commit()
    db.close()

    from conftest import issue_token

    bearer = {"Authorization": f"Bearer {issue_token(user, tenant)}"}
    with TestClient(app) as client:
        response = client.post(
            f"/api/knowledge-bases/{kb}/agent/stream",
            headers=bearer,
            json={"question": "How many annual leave days are granted?"},
        )
        assert response.status_code == 200
        events = parse_events(response.text)

    names = [name for name, _ in events]
    assert "delta" in names, f"no answer deltas in {names}"
    deltas = [payload["text"] for name, payload in events if name == "delta"]
    assert deltas == ["根据公司年假制度", "，正式员工每年享有 20 天带薪年假。"]

    # The deltas come before the final answer, and the final answer is whole.
    assert names.index("delta") < names.index("answer")
    final = dict(events)["answer"]
    assert final["answer"] == "根据公司年假制度，正式员工每年享有 20 天带薪年假。"
    assert isinstance(final["citations"], list)


MCP_SERVER_TEMPLATE = '''
import os, sys
sys.path.insert(0, {root!r})

# The model gateway is replaced before the MCP app is imported, so the tool
# answers with a fixed stream instead of calling a real model.
import services.model_gateway.answer as answer_module


class FakeClient:
    model = "fake-model"

    def complete(self, messages, **kwargs):
        raise AssertionError("the streaming path must not call complete()")

    async def stream(self, messages, *, temperature=0.2, max_tokens=800, stats=None):
        for piece in ("根据公司年假制度", "，每年 20 天。"):
            yield piece


answer_module.get_chat_client = lambda: FakeClient()

from services.mcp_server.main import app

import uvicorn
uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="error")
'''


def test_mcp_knowledge_search_streams_progress_notifications(tmp_path):
    """The enterprise MCP path streams the answer as well.

    In the Compose deployment the Agent reaches its knowledge through the MCP
    server, so the answer only appears token by token if the MCP path reports
    progress too. The client asks for a progress token and reads the
    notifications from the request's own event stream.
    """
    import asyncio
    import os
    import socket
    import subprocess
    import sys
    import time
    import uuid
    from pathlib import Path

    from services.api import database
    from services.agent_runtime.mcp_client import call_ipx_tool

    root = Path(__file__).resolve().parents[1]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    secret_value = "mcp-stream-test-secret"
    hosts = f"127.0.0.1:{port},localhost:{port}"

    database.initialize()
    db = database.connect()
    tenant, user, kb, doc = (str(uuid.uuid4()) for _ in range(4))
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'MCP Stream Tenant', ?)", (tenant, tenant))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'mcp-stream@example.test','MCP Stream','hash')", (user, tenant))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'MCP Stream KB',?)", (kb, tenant, user))
    agent_id = database.seed_agent_platform(db, tenant, user)
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,status,created_by) "
        "VALUES(?,?,?,'leave.txt','text/plain','Annual leave policy grants twenty paid days of annual leave per year.',80,'indexed',?)",
        (doc, tenant, kb, user),
    )
    db.commit()
    db.close()

    script = Path(tmp_path) / "mcp_stream_server.py"
    script.write_text(MCP_SERVER_TEMPLATE.format(root=str(root)), encoding="utf-8")

    server = subprocess.Popen(
        [sys.executable, str(script), str(port)],
        cwd=str(root),
        env={
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            "IPX_INTERNAL_HMAC_SECRET": secret_value,
            "IPX_MCP_ALLOWED_HOSTS": hosts,
        },
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        endpoint = f"http://127.0.0.1:{port}/mcp"
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                import httpx

                httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0)
                break
            except Exception:
                if server.poll() is not None:
                    raise AssertionError(f"MCP server exited early: {server.stdout.read().decode()[-2000:]}")
                time.sleep(0.3)
        else:
            raise AssertionError("the MCP server did not come up")

        published: list[str] = []

        async def on_progress(text: str) -> None:
            published.append(text)

        async def run():
            return await call_ipx_tool(
                endpoint, tenant, user, agent_id, secret_value, "knowledge_search",
                {"agent_id": agent_id, "knowledge_base_id": kb, "query": "annual leave days", "limit": 3},
                on_progress=on_progress,
            )

        result = asyncio.run(run())
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()

    assert published == ["根据公司年假制度", "，每年 20 天。"], f"no progress notifications: {published}"
    assert result["answer"] == "根据公司年假制度，每年 20 天。"
    assert result["citations"], "the streamed answer must still carry its citations"
