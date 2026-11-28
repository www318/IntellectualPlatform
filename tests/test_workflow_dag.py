import asyncio
import json

import pytest

from services.api import database
from services.workflow_engine.workflow_dag import compile_definition, condition_passes, render_value


def test_database_postgres_qmark_compatibility():
    from services.api.database import _HybridRow, _jsonb_parameter_indexes, _translate_sql

    assert _translate_sql("SELECT * FROM documents WHERE tenant_id=? AND filename='what?'") == "SELECT * FROM documents WHERE tenant_id=%s AND filename='what?'"
    assert _translate_sql("INSERT OR IGNORE INTO items(id,value) VALUES(?,?)") == "INSERT INTO items(id,value) VALUES(%s,%s) ON CONFLICT DO NOTHING"
    assert _HybridRow({"id": "x", "name": "n"})[0] == "x"
    assert _jsonb_parameter_indexes("INSERT INTO audit_logs(id,details,action) VALUES(?,?,?)") == {1}
    assert _jsonb_parameter_indexes("UPDATE tool_executions SET result_json=?,duration_ms=? WHERE id=?") == {0}


def test_compiler_levels_cycle_missing_and_duplicate_ids():
    compiled = compile_definition({"nodes": [
        {"id": "crm", "type": "DATA_SET"}, {"id": "erp", "type": "DATA_SET"},
        {"id": "sum", "type": "DATA_SUM", "depends_on": ["crm", "erp"]},
    ]})
    assert compiled["levels"] == [["crm", "erp"], ["sum"]]
    with pytest.raises(ValueError, match="cycle"):
        compile_definition({"nodes": [{"id": "a", "type": "DATA_SET", "depends_on": ["b"]}, {"id": "b", "type": "DATA_SET", "depends_on": ["a"]}]})
    with pytest.raises(ValueError, match="unknown"):
        compile_definition({"nodes": [{"id": "a", "type": "DATA_SET", "depends_on": ["missing"]}]})
    with pytest.raises(ValueError, match="duplicate"):
        compile_definition({"nodes": [{"id": "a", "type": "DATA_SET"}, {"id": "a", "type": "DATA_SET"}]})


def test_conditions_must_follow_dependencies_and_values_render():
    with pytest.raises(ValueError, match="explicit dependency"):
        compile_definition({"nodes": [{"id": "a", "type": "DATA_SET"}, {"id": "b", "type": "DATA_SET", "condition": {"source": "a", "operator": "truthy"}}]})
    assert condition_passes({"source": "a", "operator": "equals", "value": 4}, ["a"], {"a": 4})
    assert render_value({"total": "${sum.value}"}, {"sum": {"value": 9}}) == {"total": 9}


def test_workflow_management_api_is_tenant_scoped_and_admin_can_inspect_runs(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from services.api.main import app
    from services.api.security import issue_token

    db = _db(tmp_path, monkeypatch)
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('other','Other','other')")
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('other-user','other','other@example.test','Other','hash')")
    db.execute("INSERT INTO roles(id,tenant_id,name) VALUES('admin-role','t','admin')")
    db.execute("INSERT INTO user_roles(user_id,role_id) VALUES('u','admin-role')")
    db.commit()
    db.close()
    admin_headers = {"Authorization": f"Bearer {issue_token('u', 't')}"}
    other_headers = {"Authorization": f"Bearer {issue_token('other-user', 'other')}"}
    with TestClient(app) as client:
        listed = client.get("/api/v1/workflows", headers=admin_headers)
        assert listed.status_code == 200 and [item["id"] for item in listed.json()] == ["wf"]
        history = client.get("/api/v1/workflows/wf/runs", headers=admin_headers)
        assert history.status_code == 200 and history.json()[0]["id"] == "r"
        details = client.get("/api/v1/workflows/runs/r", headers=admin_headers)
        assert details.status_code == 200
        other_list = client.get("/api/v1/workflows", headers=other_headers)
        assert other_list.status_code in {200, 403}
        if other_list.status_code == 200:
            assert other_list.json() == []
        assert client.get("/api/v1/workflows/wf/runs", headers=other_headers).status_code == 404
        assert client.get("/api/v1/workflows/runs/r", headers=other_headers).status_code == 404


def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "workflow.db"))
    database.initialize()
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES('t','Tenant','tenant')")
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES('u','t','u@example.test','User','hash')")
    db.execute("INSERT INTO workflow_definitions(id,tenant_id,name) VALUES('wf','t','Workflow')")
    db.execute("INSERT INTO workflow_definition_versions(id,tenant_id,workflow_id,version,definition_json,definition_sha256) VALUES('v','t','wf',1,'{}','digest')")
    db.execute("INSERT INTO workflow_runs(id,tenant_id,workflow_id,version_id,version,started_by,temporal_workflow_id,status) VALUES('r','t','wf','v',1,'u','temporal-r','RUNNING')")
    db.commit()
    return db


def test_node_activity_is_idempotent_and_persists_attempts(tmp_path, monkeypatch):
    from services.workflow_engine.dag_activities import execute_dag_node, compensate_dag_node
    db = _db(tmp_path, monkeypatch)
    db.close()
    payload = {"tenant_id": "t", "run_id": "r", "node_id": "source", "node": {"type": "DATA_SET", "data": {"value": 7}, "compensate": {"action": "mark_compensated"}}, "inputs": [], "workflow_input": {}}
    first = asyncio.run(execute_dag_node(payload))
    second = asyncio.run(execute_dag_node(payload))
    assert first == second == 7
    db = database.connect()
    row = db.execute("SELECT status,attempt_count FROM workflow_node_runs WHERE workflow_run_id='r'").fetchone()
    assert row["status"] == "SUCCEEDED" and row["attempt_count"] == 1
    db.close()
    assert asyncio.run(compensate_dag_node({"run_id": "r", "node_id": "source"})) == "COMPENSATED"


def test_temporal_dag_failure_marks_failed_and_compensates(tmp_path, monkeypatch):
    from services.workflow_engine.dag_activities import DagWorkflow
    db = _db(tmp_path, monkeypatch)
    db.execute("UPDATE workflow_definition_versions SET definition_json=? WHERE id='v'", (json.dumps({"nodes": [
        {"id": "good", "type": "DATA_SET", "data": {"value": 1}, "compensate": {"action": "mark_compensated"}},
        {"id": "bad", "type": "DATA_SUM", "data": {"values": ["not-a-number"]}, "depends_on": ["good"]},
    ]}),))
    db.commit()
    db.close()
    payload = {"run_id": "r", "tenant_id": "t", "definition": {"nodes": [
        {"id": "good", "type": "DATA_SET", "data": {"value": 1}, "compensate": {"action": "mark_compensated"}},
        {"id": "bad", "type": "DATA_SUM", "data": {"values": ["not-a-number"]}, "depends_on": ["good"], "retry": {"max_attempts": 2}},
    ]}, "input": {}}

    class Context:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def fake_execute_activity(fn, *args, **kwargs):
        values = args if args else (kwargs.get("args") or [])
        if fn.__name__ == "execute_dag_node":
            return await fn(values[0])
        if fn.__name__ == "compensate_dag_node":
            return await fn(values[0])
        if fn.__name__ == "_mark_workflow_status":
            return await fn(*values)
        raise AssertionError(fn.__name__)

    monkeypatch.setattr("temporalio.workflow.execute_activity", fake_execute_activity)
    workflow = DagWorkflow()
    with pytest.raises(RuntimeError, match="Workflow node bad failed"):
        asyncio.run(workflow.run(payload))
    db = database.connect()
    states = {row["node_id"]: row["status"] for row in db.execute("SELECT node_id,status FROM workflow_node_runs")}
    run = db.execute("SELECT status FROM workflow_runs WHERE id='r'").fetchone()[0]
    assert states == {"good": "COMPENSATED", "bad": "FAILED"}
    assert run == "FAILED"
    db.close()
