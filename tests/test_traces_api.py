"""Trace Explorer read API: run traces, trace detail, and span list over HTTP.

Traces are written by the execution-event projection; these tests seed the
projection tables directly and exercise the three read routes for ordering,
shape, auth, 404 semantics and tenant isolation.
"""
from __future__ import annotations

import json
import uuid

from testlib import issue_token, register_account


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def _add_member(tenant_id: str, *, email: str, display_name: str) -> tuple[str, str]:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        user_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,'x')",
            (user_id, tenant_id, email, display_name),
        )
        role = db.execute("SELECT id FROM roles WHERE tenant_id=? AND name='member'", (tenant_id,)).fetchone()
        if role is None:
            role_id = str(uuid.uuid4())
            db.execute("INSERT INTO roles(id,tenant_id,name) VALUES(?,?,'member')", (role_id, tenant_id))
        else:
            role_id = role["id"]
        db.execute("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)", (tenant_id, user_id, role_id))
        db.commit()
    finally:
        db.close()
    return user_id, issue_token(user_id, tenant_id, roles=["member"])


def _seed_run(db, tenant_id: str, *, created_by: str, status: str = "succeeded") -> str:
    run_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO execution_runs(id,tenant_id,kind,status,subject_id,created_by) VALUES(?,?,'agent',?,?,?)",
        (run_id, tenant_id, status, str(uuid.uuid4()), created_by),
    )
    return run_id


def _seed_trace(db, tenant_id: str, *, execution_id: str, trace_id: str, root_span_id: str = "",
                status: str = "succeeded", started_at: str, completed_at: str | None = None,
                created_at: str) -> str:
    trace_pk = str(uuid.uuid4())
    db.execute(
        "INSERT INTO traces(id,tenant_id,execution_id,trace_id,root_span_id,status,started_at,completed_at,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (trace_pk, tenant_id, execution_id, trace_id, root_span_id, status, started_at, completed_at, created_at),
    )
    return trace_pk


def _seed_span(db, tenant_id: str, *, trace_id: str, span_id: str, parent_span_id: str = "",
               run_id: str | None = None, span_type: str = "tool", name: str,
               status: str = "succeeded", attributes: dict | None = None,
               started_at: str, ended_at: str | None = None, created_at: str) -> str:
    span_pk = str(uuid.uuid4())
    db.execute(
        "INSERT INTO spans(id,tenant_id,trace_id,span_id,parent_span_id,run_id,span_type,name,status,"
        "attributes,started_at,ended_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?::jsonb,?,?,?)",
        (
            span_pk, tenant_id, trace_id, span_id, parent_span_id, run_id, span_type, name, status,
            json.dumps(attributes if attributes is not None else {}), started_at, ended_at, created_at,
        ),
    )
    return span_pk


def _attributes(value):
    if isinstance(value, str):
        return json.loads(value)
    return value


def test_trace_reads_are_ordered_shaped_and_tenant_scoped():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Traces Tenant", "Owner", email="owner-traces@example.test")
    tenant_id, owner_id = owner["user"]["tenant_id"], owner["user"]["id"]
    member_id, member_token = _add_member(tenant_id, email="member-traces@example.test", display_name="Trace Reader")
    member = {"access_token": member_token, "user": {"id": member_id, "tenant_id": tenant_id}}
    stranger = register_account("Traces Stranger", "Stranger", email="owner-traces-stranger@example.test")
    other_tenant, other_user = stranger["user"]["tenant_id"], stranger["user"]["id"]

    db = database.connect(tenant_id)
    try:
        run_id = _seed_run(db, tenant_id, created_by=owner_id)
        trace_only_run_id = _seed_run(db, tenant_id, created_by=owner_id)
        no_trace_run_id = _seed_run(db, tenant_id, created_by=owner_id)
        # Insert the later trace first to prove the route orders by created_at, not insertion order.
        _seed_trace(
            db, tenant_id, execution_id=run_id, trace_id="trace-late", status="failed",
            started_at="2026-03-01T10:10:00+00:00", completed_at="2026-03-01T10:11:00+00:00",
            created_at="2026-03-01T10:10:00+00:00",
        )
        early_pk = _seed_trace(
            db, tenant_id, execution_id=run_id, trace_id="trace-early", root_span_id="span-root",
            status="succeeded", started_at="2026-03-01T10:00:00+00:00",
            completed_at="2026-03-01T10:00:20+00:00", created_at="2026-03-01T10:00:00+00:00",
        )
        # A running trace that has not produced any span yet, on a separate run.
        empty_pk = _seed_trace(
            db, tenant_id, execution_id=trace_only_run_id, trace_id="trace-empty", status="running",
            started_at="2026-03-01T10:20:00+00:00", completed_at=None,
            created_at="2026-03-01T10:20:00+00:00",
        )
        # Spans for early trace, inserted out of start-time order.
        root_pk = _seed_span(
            db, tenant_id, trace_id="trace-early", span_id="span-root", run_id=run_id,
            span_type="run", name="answer run", status="succeeded",
            attributes={"agent_id": "a-1", "nested": {"ok": True}}, started_at="2026-03-01T10:00:00+00:00",
            ended_at="2026-03-01T10:00:20+00:00", created_at="2026-03-01T10:00:00+00:00",
        )
        child_pk = _seed_span(
            db, tenant_id, trace_id="trace-early", span_id="span-child", parent_span_id="span-root",
            run_id=run_id, span_type="tool", name="knowledge_search", status="failed",
            attributes={"query": "renewal", "citations": 3}, started_at="2026-03-01T10:00:05+00:00",
            ended_at=None, created_at="2026-03-01T10:00:05+00:00",
        )
        _seed_span(
            db, tenant_id, trace_id="trace-late", span_id="span-late", run_id=None,
            span_type="model", name="summarise", status="cancelled",
            attributes={}, started_at="2026-03-01T10:10:01+00:00",
            ended_at="2026-03-01T10:10:02+00:00", created_at="2026-03-01T10:10:01+00:00",
        )
        db.commit()
    finally:
        db.close()

    other_db = database.connect(other_tenant)
    try:
        other_run = _seed_run(other_db, other_tenant, created_by=other_user)
        # Same trace_id / span_id strings in the other tenant must stay invisible.
        _seed_trace(
            other_db, other_tenant, execution_id=other_run, trace_id="trace-early", root_span_id="span-root",
            status="failed", started_at="2026-04-01T09:00:00+00:00",
            completed_at="2026-04-01T09:00:05+00:00", created_at="2026-04-01T09:00:00+00:00",
        )
        _seed_span(
            other_db, other_tenant, trace_id="trace-early", span_id="span-root", run_id=other_run,
            span_type="run", name="other tenant root", status="failed",
            attributes={"tenant": "other"}, started_at="2026-04-01T09:00:00+00:00",
            ended_at="2026-04-01T09:00:05+00:00", created_at="2026-04-01T09:00:00+00:00",
        )
        other_db.commit()
    finally:
        other_db.close()

    with TestClient(app) as client:
        # List run traces: ordered by created_at, projection shape, trailing member access.
        listed = client.get(f"/api/runs/{run_id}/traces", headers=_headers(member))
        assert listed.status_code == 200, listed.text
        rows = listed.json()
        assert [r["trace_id"] for r in rows] == ["trace-early", "trace-late"]
        early, late = rows
        assert set(early) == {
            "id", "execution_id", "trace_id", "root_span_id", "status",
            "started_at", "completed_at", "created_at",
        }
        assert early["id"] == early_pk
        assert early["execution_id"] == run_id
        assert early["root_span_id"] == "span-root"
        assert early["status"] == "succeeded"
        assert early["started_at"].startswith("2026-03-01T10:00:00")
        assert early["completed_at"].startswith("2026-03-01T10:00:20")
        assert early["created_at"].startswith("2026-03-01T10:00:00")
        assert late["status"] == "failed"
        assert late["root_span_id"] == ""
        assert late["started_at"].startswith("2026-03-01T10:10:00")
        assert late["completed_at"].startswith("2026-03-01T10:11:00")
        # Admin sees the same rows; a run with no trace rows is an empty list.
        assert client.get(f"/api/runs/{run_id}/traces", headers=_headers(owner)).json() == rows
        trace_only = client.get(f"/api/runs/{trace_only_run_id}/traces", headers=_headers(owner)).json()
        assert [r["trace_id"] for r in trace_only] == ["trace-empty"]
        empty = trace_only[0]
        assert empty["id"] == empty_pk
        assert empty["execution_id"] == trace_only_run_id
        assert empty["status"] == "running"
        assert empty["started_at"].startswith("2026-03-01T10:20:00")
        assert empty["completed_at"] is None
        assert empty["root_span_id"] == ""
        assert client.get(f"/api/runs/{no_trace_run_id}/traces", headers=_headers(owner)).json() == []

        # Trace detail embeds spans sorted by started_at, with attributes parsed as JSON.
        detail = client.get("/api/traces/trace-early", headers=_headers(member))
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["id"] == early_pk
        assert body["trace_id"] == "trace-early"
        assert body["execution_id"] == run_id
        assert body["status"] == "succeeded"
        spans = body["spans"]
        assert [s["span_id"] for s in spans] == ["span-root", "span-child"]
        root, child = spans
        assert root["id"] == root_pk
        assert child["id"] == child_pk
        assert set(root) == {
            "id", "trace_id", "span_id", "parent_span_id", "run_id", "span_type", "name",
            "status", "attributes", "started_at", "ended_at", "created_at",
        }
        assert root["trace_id"] == "trace-early"
        assert root["parent_span_id"] == ""
        assert root["run_id"] == run_id
        assert root["span_type"] == "run"
        assert root["name"] == "answer run"
        assert root["status"] == "succeeded"
        assert _attributes(root["attributes"]) == {"agent_id": "a-1", "nested": {"ok": True}}
        assert root["started_at"].startswith("2026-03-01T10:00:00")
        assert root["ended_at"].startswith("2026-03-01T10:00:20")
        assert child["parent_span_id"] == "span-root"
        assert child["span_type"] == "tool"
        assert child["name"] == "knowledge_search"
        assert child["status"] == "failed"
        assert _attributes(child["attributes"]) == {"query": "renewal", "citations": 3}
        assert child["started_at"].startswith("2026-03-01T10:00:05")
        assert child["ended_at"] is None

        # Span list route returns the same ordered spans, standalone.
        span_list = client.get("/api/traces/trace-early/spans", headers=_headers(owner))
        assert span_list.status_code == 200, span_list.text
        assert span_list.json() == spans

        # The failed trace carries one unattached span: null run_id and empty attributes.
        late_detail = client.get("/api/traces/trace-late", headers=_headers(owner))
        assert late_detail.status_code == 200
        assert late_detail.json()["status"] == "failed"
        assert late_detail.json()["root_span_id"] == ""
        late_spans = late_detail.json()["spans"]
        assert len(late_spans) == 1
        late_span = late_spans[0]
        assert late_span["span_id"] == "span-late"
        assert late_span["trace_id"] == "trace-late"
        assert late_span["run_id"] is None
        assert late_span["parent_span_id"] == ""
        assert late_span["span_type"] == "model"
        assert late_span["name"] == "summarise"
        assert late_span["status"] == "cancelled"
        assert _attributes(late_span["attributes"]) == {}
        assert late_span["started_at"].startswith("2026-03-01T10:10:01")
        assert late_span["ended_at"].startswith("2026-03-01T10:10:02")
        assert client.get("/api/traces/trace-late/spans", headers=_headers(owner)).json() == late_spans

        # A trace with no spans yields an empty span list both ways.
        empty_detail = client.get("/api/traces/trace-empty", headers=_headers(member))
        assert empty_detail.status_code == 200, empty_detail.text
        assert empty_detail.json()["id"] == empty_pk
        assert empty_detail.json()["status"] == "running"
        assert empty_detail.json()["completed_at"] is None
        assert empty_detail.json()["spans"] == []
        assert client.get("/api/traces/trace-empty/spans", headers=_headers(owner)).json() == []

        # The other tenant sees only its own copy of trace-early / span-root.
        other_detail = client.get("/api/traces/trace-early", headers=_headers(stranger))
        assert other_detail.status_code == 200
        other_body = other_detail.json()
        assert other_body["execution_id"] == other_run
        assert other_body["status"] == "failed"
        assert other_body["started_at"].startswith("2026-04-01T09:00:00")
        assert [s["name"] for s in other_body["spans"]] == ["other tenant root"]
        assert _attributes(other_body["spans"][0]["attributes"]) == {"tenant": "other"}
        assert client.get(f"/api/runs/{other_run}/traces", headers=_headers(stranger)).json()[0]["trace_id"] == "trace-early"
        assert client.get("/api/traces/trace-late", headers=_headers(stranger)).status_code == 404


def test_trace_routes_require_auth_and_404_for_unknown_or_foreign_ids():
    from fastapi.testclient import TestClient

    from services.api import database
    from services.api.main import app

    owner = register_account("Traces 404 Tenant", "Owner", email="owner-traces-404@example.test")
    tenant_id, owner_id = owner["user"]["tenant_id"], owner["user"]["id"]
    stranger = register_account("Traces 404 Stranger", "Stranger", email="owner-traces-404-stranger@example.test")
    other_tenant, other_user = stranger["user"]["tenant_id"], stranger["user"]["id"]

    db = database.connect(tenant_id)
    try:
        run_id = _seed_run(db, tenant_id, created_by=owner_id)
        _seed_trace(
            db, tenant_id, execution_id=run_id, trace_id="trace-own", status="running",
            started_at="2026-03-02T08:00:00+00:00", created_at="2026-03-02T08:00:00+00:00",
        )
        db.commit()
    finally:
        db.close()
    other_db = database.connect(other_tenant)
    try:
        other_run_id = _seed_run(other_db, other_tenant, created_by=other_user)
        _seed_trace(
            other_db, other_tenant, execution_id=other_run_id, trace_id="trace-foreign", status="succeeded",
            started_at="2026-03-02T09:00:00+00:00", created_at="2026-03-02T09:00:00+00:00",
        )
        other_db.commit()
    finally:
        other_db.close()

    unknown_run = str(uuid.uuid4())
    with TestClient(app) as client:
        # No token on any of the three routes.
        for path in (
            f"/api/runs/{run_id}/traces",
            "/api/traces/trace-own",
            "/api/traces/trace-own/spans",
        ):
            response = client.get(path)
            assert response.status_code == 401, (path, response.text)

        # Unknown ids and another tenant's run/trace are indistinguishable 404s.
        for path, detail in (
            (f"/api/runs/{unknown_run}/traces", "Run not found"),
            (f"/api/runs/{other_run_id}/traces", "Run not found"),
            ("/api/traces/does-not-exist", "Trace not found"),
            ("/api/traces/trace-foreign", "Trace not found"),
            ("/api/traces/does-not-exist/spans", "Trace not found"),
            ("/api/traces/trace-foreign/spans", "Trace not found"),
        ):
            response = client.get(path, headers=_headers(owner))
            assert response.status_code == 404, (path, response.text)
            assert response.json()["detail"] == detail
