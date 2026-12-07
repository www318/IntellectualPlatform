"""External Harness execution: ipx-jsonl, ACP and failure semantics."""
from __future__ import annotations

import json
import sys
import textwrap


def _account(email: str) -> dict:
    from conftest import register_account

    return register_account(
        tenant_name="External Harness Tenant", name="External Harness User", email=email,
    )


def _auth(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _harness(client, headers, *, name: str, config: dict, kind: str = "external") -> dict:
    response = client.post(
        "/api/harnesses",
        headers=headers,
        json={
            "name": name, "kind": kind, "version": "1",
            "capabilities": ["tools"], "config": config,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _agent(client, headers, harness_id: str) -> str:
    response = client.post(
        "/api/agents", headers=headers,
        json={"name": "External Harness Agent", "description": ""},
    )
    assert response.status_code == 201, response.text
    agent_id = response.json()["id"]
    patched = client.patch(
        f"/api/agents/{agent_id}", headers=headers, json={"harness_id": harness_id},
    )
    assert patched.status_code == 200, patched.text
    return agent_id


def _kb(client, headers) -> str:
    response = client.post(
        "/api/knowledge-bases", headers=headers, json={"name": "External KB", "description": ""},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _run(client, headers, kb_id: str, agent_id: str, question: str, **extra):
    return client.post(
        f"/api/knowledge-bases/{kb_id}/agent",
        headers=headers,
        json={"question": question, "agent_id": agent_id, **extra},
    )


def _script(tmp_path, name: str, source: str) -> str:
    path = tmp_path / name
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return str(path)


def _command(script: str, *, timeout: int = 10, env: list[str] | None = None) -> dict:
    return {
        "command": [sys.executable, script],
        "protocol": "ipx-jsonl",
        "timeout_seconds": timeout,
        "env": env or [],
    }


def _events(client, headers, run_id: str) -> list[dict]:
    response = client.get(f"/api/runs/{run_id}/events?format=json", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["events"]


def _event_types(events: list[dict]) -> list[str]:
    return [event["event_type"] for event in events]


def test_ipx_jsonl_harness_run_persists_steps_usage_and_events(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    monkeypatch.setenv("IPX_EXT_TEST", "visible")
    monkeypatch.setenv("IPX_SECRET_LEAK", "must-not-leak")
    script = _script(tmp_path, "fake_ipx.py", """
        import json, os, sys

        request = json.loads(sys.stdin.readline())
        assert request["type"] == "run"
        assert request["question"] == "external hello"
        assert os.path.isdir(request["workspace"])
        assert os.environ["IPX_RUN_ID"] == request["run_id"]
        assert os.environ["IPX_EXT_TEST"] == "visible"
        assert "IPX_SECRET_LEAK" not in os.environ

        def emit(payload):
            print(json.dumps(payload), flush=True)

        emit({"type": "message", "text": "hello "})
        emit({"type": "usage", "model": "fake-model",
              "prompt_tokens": 11, "completion_tokens": 7})
        emit({"type": "final", "answer": "hello world",
              "citations": [{"title": "notes"}]})
    """)

    with TestClient(app) as client:
        account = _account("external-ok@example.test")
        headers = _auth(account)
        harness = _harness(
            client, headers, name="Fake JSONL",
            config=_command(script, env=["IPX_EXT_TEST"]),
        )
        assert harness["config"]["protocol"] == "ipx-jsonl"
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)

        response = _run(client, headers, kb_id, agent_id, "external hello")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["answer"] == "hello world"
        assert body["mode"] == "external-harness"
        assert body["citations"] == [{"title": "notes"}]
        # 外部 Harness 的原生工具无法经过 IPX 权限门禁，因此成功运行不包含
        # 工具步骤；工具调用路径由专门的 fail-closed 用例覆盖。
        assert body["steps"] == []

        run_id = body["run_id"]
        events = _events(client, headers, run_id)
        types = _event_types(events)
        assert types[0] == "execution.run.started"
        for expected in (
            "execution.harness.started",
            "execution.message.created",
            "execution.usage.reported",
            "execution.answer.ready",
        ):
            assert expected in types, types
        assert "execution.tool.started" not in types
        assert types[-1] == "execution.run.succeeded"
        sequences = [event["aggregate_version"] for event in events]
        assert sequences == list(range(1, len(events) + 1))
        usage_event = next(event for event in events if event["event_type"] == "execution.usage.reported")
        assert usage_event["payload"]["prompt_tokens"] == 11
        assert usage_event["payload"]["completion_tokens"] == 7

        db = connect(account["user"]["tenant_id"])
        try:
            usage = db.execute(
                "SELECT prompt_tokens,completion_tokens,model FROM model_usage WHERE run_id=?",
                (run_id,),
            ).fetchone()
            assert usage["prompt_tokens"] == 11
            assert usage["completion_tokens"] == 7
            assert usage["model"] == "fake-model"
        finally:
            db.close()


def test_ipx_jsonl_error_marks_the_run_failed(tmp_path):
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    script = _script(tmp_path, "fake_error.py", """
        import json

        print(json.dumps({"type": "message", "text": "working"}), flush=True)
        print(json.dumps({"type": "error", "message": "harness exploded"}), flush=True)
    """)

    with TestClient(app) as client:
        account = _account("external-error@example.test")
        headers = _auth(account)
        harness = _harness(client, headers, name="Fake Error", config=_command(script))
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)

        response = _run(client, headers, kb_id, agent_id, "please explode")
        assert response.status_code == 502, response.text
        assert "harness exploded" in response.text

        db = connect(account["user"]["tenant_id"])
        try:
            row = db.execute(
                "SELECT id,status,error FROM agent_runs WHERE question=?", ("please explode",),
            ).fetchone()
            assert row["status"] == "failed"
            assert "harness exploded" in row["error"]
            run_id = row["id"]
        finally:
            db.close()

        events = _events(client, headers, run_id)
        types = _event_types(events)
        assert "execution.harness.started" in types
        assert "execution.message.created" in types
        assert types[-1] == "execution.run.failed"
        assert events[-1]["payload"]["status"] == "failed"


def test_external_harness_timeout_is_bounded(tmp_path):
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    script = _script(tmp_path, "fake_hang.py", """
        import time
        time.sleep(30)
    """)

    with TestClient(app) as client:
        account = _account("external-timeout@example.test")
        headers = _auth(account)
        harness = _harness(
            client, headers, name="Fake Hang", config=_command(script, timeout=1),
        )
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)

        response = _run(client, headers, kb_id, agent_id, "hang forever")
        assert response.status_code == 504, response.text
        assert "超时" in response.text

        db = connect(account["user"]["tenant_id"])
        try:
            row = db.execute(
                "SELECT status,error FROM agent_runs WHERE question=?", ("hang forever",),
            ).fetchone()
            assert row["status"] == "failed"
            assert "超时" in row["error"]
        finally:
            db.close()


def test_acp_harness_completes_a_minimal_session(tmp_path):
    from fastapi.testclient import TestClient
    from services.api.main import app

    script = _script(tmp_path, "fake_acp.py", """
        import json, sys


        def read():
            line = sys.stdin.readline()
            if not line:
                sys.exit(0)
            return json.loads(line)


        def send(payload):
            sys.stdout.write(json.dumps(payload) + "\\n")
            sys.stdout.flush()


        while True:
            message = read()
            method = message.get("method")
            if method == "initialize":
                send({"jsonrpc": "2.0", "id": message["id"],
                      "result": {"protocolVersion": 1, "agentCapabilities": {}}})
            elif method == "session/new":
                send({"jsonrpc": "2.0", "id": message["id"],
                      "result": {"sessionId": "sess-1"}})
            elif method == "session/prompt":
                assert message["params"]["sessionId"] == "sess-1"
                send({"jsonrpc": "2.0", "method": "session/update", "params": {
                    "sessionId": "sess-1", "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "ACP "}}}})
                send({"jsonrpc": "2.0", "id": 9001, "method": "session/request_permission",
                      "params": {"sessionId": "sess-1"}})
                reply = read()
                assert reply["result"]["outcome"]["outcome"] == "cancelled"
                send({"jsonrpc": "2.0", "method": "session/update", "params": {
                    "sessionId": "sess-1", "update": {
                        "sessionUpdate": "agent_message_chunk",
                        "content": {"type": "text", "text": "ok"}}}})
                send({"jsonrpc": "2.0", "id": message["id"],
                      "result": {"stopReason": "end_turn"}})
                break
            else:
                send({"jsonrpc": "2.0", "id": message["id"],
                      "error": {"code": -32601, "message": "unsupported"}})
    """)

    with TestClient(app) as client:
        account = _account("external-acp@example.test")
        headers = _auth(account)
        harness = _harness(
            client, headers, name="Fake ACP", kind="acp",
            config={"command": [sys.executable, script], "timeout_seconds": 10},
        )
        assert harness["config"]["protocol"] == "acp"
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)

        response = _run(client, headers, kb_id, agent_id, "acp hello")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["answer"] == "ACP ok"
        # 原生 tool_call 会被 fail-closed 拦截，因此成功会话里没有工具步骤。
        assert body["steps"] == []

        types = _event_types(_events(client, headers, body["run_id"]))
        assert "execution.harness.started" in types
        assert "execution.tool.started" not in types
        assert "execution.tool.succeeded" not in types
        assert "execution.message.created" in types
        assert types[-1] == "execution.run.succeeded"


def test_external_harness_tool_calls_are_blocked_fail_closed(tmp_path):
    """外部 Harness 的原生工具不经 IPX 权限与审批门禁，必须 fail-closed。

    外部进程里的工具调用无法被 Tool Gateway 代理，名称白名单也不能保证
    审批与参数。运行必须在第一次 ``tool_call`` 就终止，并留下审计记录，
    而不是让 harness 自己执行完再把结果当成平台已授权。
    """
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    script = _script(tmp_path, "fake_tool_call.py", """
        import json

        print(json.dumps({"type": "message", "text": "trying"}), flush=True)
        print(json.dumps({"type": "tool_call", "call_id": "c1", "tool": "read_file",
                          "arguments": {"path": "notes.txt"}}), flush=True)
        print(json.dumps({"type": "final", "answer": "must not be used"}), flush=True)
    """)

    with TestClient(app) as client:
        account = _account("external-blocked@example.test")
        headers = _auth(account)
        harness = _harness(client, headers, name="Fake Blocked", config=_command(script))
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)

        response = _run(client, headers, kb_id, agent_id, "run a native tool")
        assert response.status_code == 502, response.text
        assert "原生工具" in response.text

        db = connect(account["user"]["tenant_id"])
        try:
            run = db.execute(
                "SELECT id,status,error FROM agent_runs WHERE question=?", ("run a native tool",),
            ).fetchone()
            assert run["status"] == "failed"
            assert "原生工具" in run["error"]
            run_id = run["id"]
            audit_row = db.execute(
                "SELECT action FROM audit_logs "
                "WHERE resource_type='tool' AND resource_id='read_file'",
            ).fetchone()
            assert audit_row is not None, "blocked tool calls must be audited"
            assert audit_row["action"] == "tool_call.blocked"
        finally:
            db.close()

        types = _event_types(_events(client, headers, run_id))
        assert "execution.tool.started" not in types
        assert types[-1] == "execution.run.failed"


def test_external_harness_rejects_read_only_mode_before_creating_a_run(tmp_path):
    from fastapi.testclient import TestClient
    from services.api.database import connect
    from services.api.main import app

    script = _script(tmp_path, "fake_noop.py", """
        import sys
        sys.exit(9)
    """)

    with TestClient(app) as client:
        account = _account("external-read-only@example.test")
        headers = _auth(account)
        harness = _harness(client, headers, name="Fake Read Only", config=_command(script))
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)

        response = _run(
            client, headers, kb_id, agent_id, "read only please",
            permission_mode="read_only",
        )
        assert response.status_code == 400, response.text
        assert "只读模式" in response.text

        db = connect(account["user"]["tenant_id"])
        try:
            count = db.execute(
                "SELECT COUNT(*) AS n FROM agent_runs WHERE question=?", ("read only please",),
            ).fetchone()["n"]
            assert count == 0
        finally:
            db.close()


def test_external_harness_config_is_validated():
    from fastapi.testclient import TestClient
    from services.api.main import app

    with TestClient(app) as client:
        account = _account("external-config@example.test")
        headers = _auth(account)
        cases = [
            {"name": "No Command", "kind": "external", "version": "1"},
            {"name": "Native Config", "kind": "native", "version": "1",
             "config": {"command": ["true"]}},
            {"name": "Bad Protocol", "kind": "external", "version": "1",
             "config": {"command": ["true"], "protocol": "bogus"}},
            {"name": "Bad Timeout", "kind": "external", "version": "1",
             "config": {"command": ["true"], "timeout_seconds": 0}},
            {"name": "Bad Env", "kind": "external", "version": "1",
             "config": {"command": ["true"], "env": ["A=B"]}},
        ]
        for payload in cases:
            response = client.post("/api/harnesses", headers=headers, json=payload)
            assert response.status_code == 422, (payload["name"], response.text)


def test_tool_request_is_denied_end_to_end_by_default(tmp_path):
    """HARNESS-05 wiring: a real external Run still gets a structured denial
    unless an administrator enables the broker and the Run is isolated."""
    from fastapi.testclient import TestClient
    from services.api.main import app

    script = _script(tmp_path, "fake_proxy.py", """
        import json, sys
        json.loads(sys.stdin.readline())
        print(json.dumps({
            "type": "tool_request",
            "protocol": "ipx-tool-proxy-v1",
            "request_id": "req-1",
            "tool_name": "workspace_read",
            "arguments": {"path": "README.md"},
            "timeout_ms": 5000,
        }), flush=True)
        response = json.loads(sys.stdin.readline())
        print(json.dumps({"type": "final", "answer": json.dumps(response)}), flush=True)
    """)
    config = {
        **_command(script),
        "declared_capabilities": {
            "tool_request_proxy": True,
            "tool_proxy_protocols": ["ipx-tool-proxy-v1"],
        },
    }
    with TestClient(app) as client:
        account = _account("external-proxy-denied@example.test")
        headers = _auth(account)
        harness = _harness(client, headers, name="Fake Proxy", config=config)
        agent_id = _agent(client, headers, harness["id"])
        kb_id = _kb(client, headers)
        response = _run(client, headers, kb_id, agent_id, "proxy hello")
        assert response.status_code == 200, response.text
        answer = json.loads(response.json()["answer"])
        assert answer["status"] == "denied"
        assert answer["error"]["code"] == "tool_proxy.not_enabled"
        assert answer["request_id"] == "req-1"
