"""HARNESS-04: bidirectional JSONL tool protocol (deny-only).

The channel is real: a Harness that declares ``ipx-tool-proxy-v1`` may send
``tool_request`` and receives a structured ``tool_response`` over stdin. Until
the Controlled Tool Broker (HARNESS-05) exists every request is answered
``denied`` — the protocol never executes anything.
"""
from __future__ import annotations

import asyncio
import json
import sys
import textwrap

import pytest

from services.agent_runtime import external
from services.agent_runtime.tool_proxy import ToolResponse

_PROXY_DECLARED = {
    "declared_capabilities": {
        "tool_request_proxy": True,
        "tool_proxy_protocols": ["ipx-tool-proxy-v1"],
    },
}


def _run(tmp_path, source: str, *, config: dict | None = None, tool_handler=None):
    workspace = tmp_path / "workspace"
    workspace.mkdir(exist_ok=True)
    script = tmp_path / "harness.py"
    script.write_text(textwrap.dedent(source), encoding="utf-8")
    events: list[dict] = []

    async def emit(payload: dict) -> None:
        events.append(payload)

    merged = {
        "command": [sys.executable, str(script)],
        "protocol": "ipx-jsonl",
        "timeout_seconds": 10,
        **_PROXY_DECLARED,
        **(config or {}),
    }
    result = asyncio.run(external.run_external_harness(
        config=merged,
        workspace_dir=str(workspace),
        question="q",
        run_id="run-1",
        tenant_id="tenant-1",
        agent_id="agent-1",
        permission_mode="read-only",
        emit=emit,
        tool_handler=tool_handler,
    ))
    return result, events


def _request_line(request_id: str = "req-1", **overrides) -> str:
    payload = {
        "type": "tool_request",
        "protocol": "ipx-tool-proxy-v1",
        "request_id": request_id,
        "tool_name": "fs.read",
        "arguments": {"path": "a.txt"},
        "timeout_ms": 5000,
    }
    payload.update(overrides)
    return json.dumps(payload)


def test_tool_request_is_answered_denied(tmp_path):
    result, events = _run(tmp_path, f"""
        import json, sys
        json.loads(sys.stdin.readline())
        print({_request_line()!r}, flush=True)
        response = json.loads(sys.stdin.readline())
        print(json.dumps({{"type": "final", "answer": json.dumps(response)}}), flush=True)
    """)
    answer = json.loads(result.answer)
    assert answer["type"] == "tool_response"
    assert answer["request_id"] == "req-1"
    assert answer["status"] == "denied"
    assert answer["error"]["code"] == "tool_proxy.not_enabled"
    assert answer["error"]["retryable"] is False
    assert not [event for event in events if event["type"] == "tool_call_started"]


def test_identity_fields_terminate_the_run(tmp_path):
    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run(tmp_path, f"""
            import json, sys
            json.loads(sys.stdin.readline())
            print({_request_line(tenant_id="other-tenant")!r}, flush=True)
            print(json.dumps({{"type": "final", "answer": "should-not-arrive"}}), flush=True)
        """)
    assert "身份字段" in str(excinfo.value)


def test_duplicate_request_ids_are_denied(tmp_path):
    result, _ = _run(tmp_path, f"""
        import json, sys
        json.loads(sys.stdin.readline())
        codes = []
        for _ in range(2):
            print({_request_line()!r}, flush=True)
            codes.append(json.loads(sys.stdin.readline())["error"]["code"])
        print(json.dumps({{"type": "final", "answer": json.dumps(codes)}}), flush=True)
    """)
    assert json.loads(result.answer) == [
        "tool_proxy.not_enabled",
        "tool_proxy.duplicate_request",
    ]


def test_cancelled_request_is_answered_cancelled(tmp_path):
    result, _ = _run(tmp_path, f"""
        import json, sys
        json.loads(sys.stdin.readline())
        print({_request_line(cancelled=True)!r}, flush=True)
        response = json.loads(sys.stdin.readline())
        print(json.dumps({{"type": "final", "answer": json.dumps(response)}}), flush=True)
    """)
    answer = json.loads(result.answer)
    assert answer["status"] == "cancelled"
    assert answer["cancelled"] is True
    assert answer["error"]["code"] == "tool_proxy.cancelled"


def test_undeclared_harness_cannot_use_tool_requests(tmp_path):
    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run(tmp_path, f"""
            import json, sys
            json.loads(sys.stdin.readline())
            print({_request_line()!r}, flush=True)
        """, config={
            "declared_capabilities": {
                "tool_request_proxy": False,
                "tool_proxy_protocols": [],
            },
        })
    assert "未声明" in str(excinfo.value)


def test_unknown_fields_violate_the_contract(tmp_path):
    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run(tmp_path, f"""
            import json, sys
            json.loads(sys.stdin.readline())
            print({_request_line(unknown="x")!r}, flush=True)
        """)
    assert "违反" in str(excinfo.value)


def test_declared_proxy_keeps_stdin_open_for_normal_runs(tmp_path):
    result, _ = _run(tmp_path, """
        import json, sys
        request = json.loads(sys.stdin.readline())
        assert request["type"] == "run"
        print(json.dumps({"type": "final", "answer": "ok"}), flush=True)
    """)
    assert result.answer == "ok"


def test_injected_tool_handler_receives_request(tmp_path):
    seen: dict = {}

    async def handler(request, isolated: bool):
        seen["tool"] = request.tool_name
        seen["isolated"] = isolated
        return ToolResponse(
            request_id=request.request_id, status="succeeded",
            result={"content": "ok"},
        )

    result, _ = _run(tmp_path, f"""
        import json, sys
        json.loads(sys.stdin.readline())
        print({_request_line(tool_name="workspace_read")!r}, flush=True)
        response = json.loads(sys.stdin.readline())
        print(json.dumps({{"type": "final", "answer": json.dumps(response)}}), flush=True)
    """, tool_handler=handler)
    answer = json.loads(result.answer)
    assert answer["status"] == "succeeded"
    assert answer["result"] == {"content": "ok"}
    assert seen["tool"] == "workspace_read"
    assert isinstance(seen["isolated"], bool)


def test_tool_request_spam_is_capped(tmp_path):
    with pytest.raises(external.ExternalHarnessError) as excinfo:
        _run(tmp_path, f"""
            import json, sys
            json.loads(sys.stdin.readline())
            for index in range(300):
                print({_request_line("req")!r}.replace('"req"', '"req-%d"' % index), flush=True)
                sys.stdin.readline()
        """)
    assert "工具请求超过" in str(excinfo.value)
