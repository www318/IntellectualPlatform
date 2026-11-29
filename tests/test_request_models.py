"""请求模型对数据库行的兼容性。

Temporal 恢复运行与队列执行会把 ``agent_runs`` 的 UUID 列直接传进
``QueryRequest``；模型必须接受 UUID，否则排队运行的 Agent 永远无法执行。
"""
from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from services.api.routers.models import QueryRequest


def test_query_request_coerces_uuid_identifiers_from_database_rows():
    agent_id, conversation_id = uuid.uuid4(), uuid.uuid4()
    body = QueryRequest(question="年假有多少天？", agent_id=agent_id, conversation_id=conversation_id)
    assert body.agent_id == str(agent_id)
    assert body.conversation_id == str(conversation_id)


def test_query_request_accepts_json_strings_and_missing_identifiers():
    body = QueryRequest(question="年假有多少天？", agent_id="agent-1")
    assert body.agent_id == "agent-1" and body.conversation_id is None


def test_query_request_still_rejects_too_short_questions():
    with pytest.raises(ValidationError):
        QueryRequest(question="?")
