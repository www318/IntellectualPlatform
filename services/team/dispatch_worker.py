"""协作任务的数据库 Worker（docs/specs/ipx-collaboration-durable-worker）。

API 只把任务推进到 RUNNING 并写入 QUEUED 执行记录；本 Worker 轮询数据库、
认领任务、调用 Agent、写回结果，并在成功后入队下游就绪任务。

可靠性边界：
* 认领用 ``FOR UPDATE SKIP LOCKED`` + 租约，两个 Worker 不会拿到同一条记录；
* 执行记录用 ``lease_generation`` 做 fencing，被接管后的旧 Worker 写不进结果；
* 租约过期时，未创建 Agent 子运行的任务回到 QUEUED，已创建的任务标记
  ``UNCERTAIN`` 并终止协作运行——宁可让人确认，也不盲目重跑可能有副作用的操作。
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
from contextlib import suppress
from typing import Any

from services.api import collaboration_executions as queue
from services.api import collaboration_store, database
from services.api.audit_log import record_event
from services.api.collaboration_executor import (
    Runner,
    build_question,
    completed_payload,
    error_message,
    run_agent,
)
from services.api.collaboration_store import CollaborationConflict, CollaborationNotFound
from services.api.secrets import validate_startup

logger = logging.getLogger("ipx.collaboration.worker")

LEASE_SECONDS = int(os.getenv("IPX_COLLABORATION_LEASE_SECONDS", "120"))
POLL_SECONDS = float(os.getenv("IPX_COLLABORATION_POLL_SECONDS", "2"))
MAX_CONFLICT_RETRIES = 3


def worker_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


async def main() -> None:
    # 经 collaboration_executor.run_agent 调用 Agent，Agent 的 MCP 签名需要
    # IPX_INTERNAL_HMAC_SECRET。放在轮询循环之外：strict 模式下缺密钥直接退出，
    # 不能被单次轮询的 `except Exception` 吞掉。
    validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))
    owner = worker_owner()
    logger.info("collaboration dispatch worker started owner=%s lease=%ss poll=%ss",
                owner, LEASE_SECONDS, POLL_SECONDS)
    while True:
        try:
            worked = await dispatch_once(owner)
        except Exception:  # 单次轮询失败不应该让 Worker 退出
            logger.exception("collaboration dispatch tick failed")
            worked = False
        if not worked:
            await asyncio.sleep(POLL_SECONDS)


async def dispatch_once(owner: str, runner: Runner | None = None,
                        tenant_id: str | None = None) -> bool:
    """扫描租户：先恢复过期执行，再认领并执行一条任务。"""
    for tenant in ([tenant_id] if tenant_id else _tenant_ids()):
        recover(tenant)
        claimed = _claim(tenant, owner)
        if claimed is None:
            continue
        await _execute(tenant, owner, claimed, runner)
        return True
    return False


def recover(tenant_id: str) -> int:
    """恢复过期执行；返回进入 UNCERTAIN、等待人工对账的任务数。

    已有 Agent 子运行的执行不会被自动重跑：结果可能已产生副作用，
    必须由管理员读取子运行后通过对账接口写回结论。
    """
    rows = _sweep(tenant_id)
    for row in rows:
        logger.warning("execution %s is UNCERTAIN; awaiting reconciliation", row["id"])
    return len(rows)


def _tenant_ids() -> list[str]:
    db = database.connect()
    try:
        rows = db.execute("SELECT id FROM tenants ORDER BY id LIMIT 500").fetchall()
        return [str(row["id"]) for row in rows]
    finally:
        db.close()


def _sweep(tenant_id: str) -> list[dict[str, Any]]:
    db = database.connect(tenant_id)
    try:
        uncertain = queue.expire_stale(db, tenant_id)
        db.commit()
        return uncertain
    finally:
        db.close()


def _claim(tenant_id: str, owner: str) -> dict[str, Any] | None:
    db = database.connect(tenant_id)
    try:
        row = queue.claim_next(db, tenant_id, owner=owner, lease_seconds=LEASE_SECONDS)
        db.commit()
        return row
    finally:
        db.close()


async def _execute(tenant_id: str, owner: str, row: dict[str, Any],
                   runner: Runner | None = None) -> None:
    generation = int(row["lease_generation"])

    db = database.connect(tenant_id)
    try:
        try:
            run, _ = collaboration_store.load_run(db, tenant_id, row["run_id"])
        except CollaborationNotFound:
            run = None
        task = run.tasks.get(row["task_id"]) if run is not None else None
        if run is None or run.terminal or task is None or task.status != "RUNNING":
            queue.finish(db, row["id"], owner=owner, generation=generation,
                         status=queue.FAILED, error="run is no longer running")
            db.commit()
            return
        agent_id = str(task.assignee or "")
        user_id = str(row.get("requested_by") or "")
        question = build_question(run, task)
        child_run_id = row.get("child_run_id")
    finally:
        db.close()

    if not agent_id:
        _apply_outcome(tenant_id, row, owner, error="task has no assignee")
        return

    execute = runner or _default_runner(tenant_id, user_id)

    try:
        if not child_run_id:
            created = await execute(agent_id, question, None)
            child_run_id = str(created.get("run_id") or "")
            if not child_run_id:
                raise RuntimeError("Agent 子运行创建失败：缺少 run_id")
            if not _mark_running(tenant_id, row["id"], owner, generation, child_run_id):
                logger.warning("lease lost before running execution %s", row["id"])
                return

        heartbeat = asyncio.create_task(
            _heartbeat(tenant_id, row["id"], owner, generation)
        )
        try:
            result = await execute(agent_id, question, child_run_id)
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        payload = completed_payload(result, child_run_id)
    except Exception as error:
        _apply_outcome(tenant_id, row, owner, error=error_message(error))
        return

    _apply_outcome(tenant_id, row, owner, payload=payload)


def _default_runner(tenant_id: str, user_id: str) -> Runner:
    async def execute(agent_id: str, question: str, child_run_id: str | None) -> dict[str, Any]:
        return await run_agent(tenant_id, user_id, agent_id, question, child_run_id)

    return execute


def _mark_running(tenant_id: str, execution_id: str, owner: str, generation: int,
                  child_run_id: str) -> bool:
    db = database.connect(tenant_id)
    try:
        ok = queue.mark_running(db, execution_id, owner=owner, generation=generation,
                                child_run_id=child_run_id)
        db.commit()
        return ok
    finally:
        db.close()


async def _heartbeat(tenant_id: str, execution_id: str, owner: str, generation: int) -> None:
    interval = max(5, LEASE_SECONDS // 3)
    while True:
        await asyncio.sleep(interval)
        ok = await asyncio.to_thread(_beat, tenant_id, execution_id, owner, generation)
        if not ok:
            logger.warning("lease lost for execution %s", execution_id)
            return


def _beat(tenant_id: str, execution_id: str, owner: str, generation: int) -> bool:
    db = database.connect(tenant_id)
    try:
        ok = queue.heartbeat(db, execution_id, owner=owner, generation=generation,
                             lease_seconds=LEASE_SECONDS)
        db.commit()
        return ok
    finally:
        db.close()


def _apply_outcome(tenant_id: str, row: dict[str, Any], owner: str, *,
                   payload: dict[str, Any] | None = None, error: str = "") -> None:
    execution_id = row["id"]
    run_id = row["run_id"]
    task_id = row["task_id"]
    generation = int(row["lease_generation"])
    user_id = row.get("requested_by")

    for _ in range(MAX_CONFLICT_RETRIES):
        db = database.connect(tenant_id)
        try:
            finished = queue.finish(
                db, execution_id, owner=owner, generation=generation,
                status=queue.FAILED if error else queue.SUCCEEDED,
                result=payload, error=error,
            )
            if not finished:
                db.rollback()
                return

            try:
                run, version = collaboration_store.load_run(db, tenant_id, run_id)
            except CollaborationNotFound:
                db.commit()
                return

            task = run.tasks.get(task_id)
            if task is None or task.status != "RUNNING":
                db.commit()
                return

            if error:
                run.fail(task.spec.task_id, error)
                action = "collaboration.task.fail"
                details = {"task_id": task_id, "error": error}
            else:
                run.complete(task.spec.task_id, payload)
                action = "collaboration.task.complete"
                details = {"task_id": task_id}
                queue.advance_ready(db, tenant_id, run, user_id)

            collaboration_store.save_run(db, run, expected_version=version)
            record_event(
                db, tenant_id=tenant_id, user_id=user_id, action=action,
                resource_type="collaboration_run", resource_id=run_id, details=details,
            )
            db.commit()
            return
        except CollaborationConflict:
            db.rollback()
            continue
        finally:
            db.close()
    logger.warning("collaboration outcome %s lost to concurrent writers", execution_id)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
