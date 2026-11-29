from __future__ import annotations

import asyncio
import json
import uuid
from datetime import timedelta
from typing import Any

from temporalio import activity, workflow
from temporalio.common import RetryPolicy


def _execute(node_type: str, data: dict, inputs: list, workflow_input: dict):
    if node_type == "DATA_SET":
        return data.get("value", workflow_input.get(data.get("input_key")))
    if node_type == "DATA_COPY":
        if not inputs:
            return data.get("value")
        return inputs[0]
    if node_type == "DATA_MERGE":
        return inputs
    if node_type == "DATA_SUM":
        values = data.get("values", inputs)
        return sum(float(value) for value in values)
    raise ValueError("Activity is not registered")


def _agent_query(db, payload: dict):
    """知识问答节点：沿用 API 的检索 + 生成 + ACL 过滤，不另写一套。"""
    data = payload["node"].get("data") or {}
    user_id = str(payload.get("user_id") or "")
    if not user_id:
        raise ValueError("AGENT_QUERY requires the run initiator")
    from services.api.routers.common import knowledge_answer

    return knowledge_answer(
        db, payload["tenant_id"], str(data["knowledge_base_id"]),
        str(data["question"]), int(data.get("limit") or 5), user_id,
    )


@activity.defn
async def execute_dag_node(payload: dict) -> Any:
    from services.api.database import connect
    db = connect(payload.get("tenant_id"))
    started = False
    try:
        row = db.execute("SELECT status FROM workflow_node_runs WHERE workflow_run_id=? AND node_id=?", (payload["run_id"], payload["node_id"])).fetchone()
        if row and row["status"] == "SUCCEEDED":
            saved = db.execute("SELECT output_json FROM workflow_node_runs WHERE workflow_run_id=? AND node_id=?", (payload["run_id"], payload["node_id"])).fetchone()
            return json.loads(saved["output_json"])
        if row and row["status"] == "COMPENSATED":
            raise RuntimeError("Workflow node was already compensated")
        if not row:
            db.execute("INSERT INTO workflow_node_runs(id,tenant_id,workflow_run_id,node_id,node_type,status,input_json,compensation_json,attempt_count,started_at) VALUES(?,?,?,?,?,'RUNNING',?,?,1,CURRENT_TIMESTAMP)", (str(uuid.uuid4()), payload["tenant_id"], payload["run_id"], payload["node_id"], payload["node"]["type"], json.dumps(payload["inputs"]), json.dumps(payload["node"].get("compensate") or {})))
        else:
            db.execute("UPDATE workflow_node_runs SET status='RUNNING',compensation_json=?,attempt_count=attempt_count+1,error='',started_at=CURRENT_TIMESTAMP WHERE workflow_run_id=? AND node_id=?", (json.dumps(payload["node"].get("compensate") or {}), payload["run_id"], payload["node_id"]))
        db.commit()
        started = True
        await asyncio.sleep(0)
        result = (
            _agent_query(db, payload)
            if payload["node"]["type"] == "AGENT_QUERY"
            else _execute(payload["node"]["type"], payload["node"].get("data", {}), payload["inputs"], payload.get("workflow_input", {}))
        )
        db.execute("UPDATE workflow_node_runs SET status='SUCCEEDED',output_json=?,completed_at=CURRENT_TIMESTAMP WHERE workflow_run_id=? AND node_id=?", (json.dumps(result, ensure_ascii=False, default=str), payload["run_id"], payload["node_id"]))
        db.commit()
        return result
    except Exception as error:
        if started:
            db.execute("UPDATE workflow_node_runs SET status='FAILED',error=?,completed_at=CURRENT_TIMESTAMP WHERE workflow_run_id=? AND node_id=?", (str(error)[:1000], payload["run_id"], payload["node_id"]))
            db.commit()
        raise
    finally:
        db.close()


@activity.defn
async def compensate_dag_node(payload: dict) -> str:
    from services.api.database import connect
    db = connect(payload.get("tenant_id"))
    try:
        node = db.execute("SELECT status,compensation_json FROM workflow_node_runs WHERE workflow_run_id=? AND node_id=?", (payload["run_id"], payload["node_id"])).fetchone()
        if not node or node["status"] == "COMPENSATED":
            return "COMPENSATED"
        action = json.loads(node["compensation_json"])
        if action and action.get("action") != "mark_compensated":
            raise ValueError("Unsupported compensation action")
        db.execute("UPDATE workflow_node_runs SET status='COMPENSATED',completed_at=CURRENT_TIMESTAMP WHERE workflow_run_id=? AND node_id=? AND status='SUCCEEDED'", (payload["run_id"], payload["node_id"]))
        db.commit()
        return "COMPENSATED"
    finally:
        db.close()


with workflow.unsafe.imports_passed_through():
    from services.workflow_engine.workflow_dag import compile_definition, condition_passes, render_value


@workflow.defn
class DagWorkflow:
    @workflow.run
    async def run(self, payload: dict) -> dict:
        compiled = compile_definition(payload["definition"])
        nodes, levels = compiled["nodes"], compiled["levels"]
        results: dict = {}
        succeeded: list[str] = []
        try:
            await workflow.execute_activity(_mark_workflow_status, args=[payload["tenant_id"], payload["run_id"], "RUNNING", ""], start_to_close_timeout=timedelta(seconds=20))
            for level in levels:
                runnable = []
                for node_id in level:
                    node = nodes[node_id]
                    if not condition_passes(node.get("condition"), node.get("depends_on", []), results):
                        results[node_id] = None
                        continue
                    node_inputs = [render_value(value, {**payload.get("input", {}), **results}) for value in node.get("data", {}).values()]
                    node_inputs += [results[parent] for parent in node.get("depends_on", []) if parent in results]
                    runnable.append((node_id, node, node_inputs))
                tasks = []
                for node_id, node, node_inputs in runnable:
                    tasks.append(workflow.execute_activity(
                        execute_dag_node,
                        {**payload, "node_id": node_id, "node": node, "inputs": node_inputs, "workflow_input": payload.get("input", {})},
                        start_to_close_timeout=timedelta(seconds=float(node.get("timeout_seconds", 30))),
                        retry_policy=RetryPolicy(maximum_attempts=int(node.get("retry", {}).get("max_attempts", 1))),
                    ))
                outcomes = await asyncio.gather(*tasks, return_exceptions=True)
                failures = []
                for (node_id, _node, _inputs), outcome in zip(runnable, outcomes):
                    if isinstance(outcome, BaseException):
                        failures.append((node_id, outcome))
                    else:
                        results[node_id] = outcome
                        succeeded.append(node_id)
                if failures:
                    raise RuntimeError(f"Workflow node {failures[0][0]} failed: {failures[0][1]}")
            await workflow.execute_activity(_mark_workflow_status, args=[payload["tenant_id"], payload["run_id"], "SUCCEEDED", json.dumps({"status": "SUCCEEDED", "results": results}, ensure_ascii=False)], start_to_close_timeout=timedelta(seconds=20))
            return {"status": "SUCCEEDED", "results": results}
        except Exception as error:
            for node_id in reversed(succeeded):
                node = nodes[node_id]
                if node.get("compensate"):
                    await workflow.execute_activity(
                        compensate_dag_node, {**payload, "node_id": node_id},
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=RetryPolicy(maximum_attempts=3),
                    )
            await workflow.execute_activity(_mark_workflow_status, args=[payload["tenant_id"], payload["run_id"], "FAILED", str(error)[:1000]], start_to_close_timeout=timedelta(seconds=20))
            raise


@activity.defn
async def _mark_workflow_status(tenant_id: str, run_id: str, status: str, result_or_error: str) -> None:
    from services.api.database import connect
    db = connect(tenant_id)
    try:
        if status == "SUCCEEDED":
            db.execute("UPDATE workflow_runs SET status=?,result_json=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (status, result_or_error, run_id))
        elif status == "FAILED":
            db.execute("UPDATE workflow_runs SET status=?,error=?,completed_at=CURRENT_TIMESTAMP WHERE id=?", (status, result_or_error, run_id))
        else:
            db.execute("UPDATE workflow_runs SET status=?,started_at=COALESCE(started_at,CURRENT_TIMESTAMP) WHERE id=?", (status, run_id))
        db.commit()
    finally:
        db.close()
