"""协作工作流的 Activity：把权威快照写进 PostgreSQL。

Workflow 里不能做 I/O，落库只能走 Activity。这里用 upsert 而不是带版本比较
的 update：Temporal 模式下工作流是唯一写入者，重复执行同一个 Activity 应当
得到同样的结果（幂等），不需要也不应该和别的写入者争版本。

审计与快照在同一个事务里写，和数据库模式「状态变更 + 审计」的原子性一致；
审计事件的 ID 由业务键派生，所以 Activity 重试只会写同一行。
"""
from __future__ import annotations

from temporalio import activity

from services.team.orchestrator import CollaborationRun


@activity.defn(name="persist_collaboration_snapshot")
def persist_collaboration_snapshot(tenant_id: str, run: dict, version: int,
                                   audit_events: list[dict] | None = None,
                                   workflow_id: str = "", lifecycle_status: str = "RUNNING") -> int:
    from services.api import database
    from services.api.audit_log import record_event
    from services.api.collaboration_store import upsert_snapshot

    db = database.connect(tenant_id)
    try:
        upsert_snapshot(db, CollaborationRun.from_dict(run), version=version)
        if workflow_id:
            from services.api.collaboration_store import set_temporal_lifecycle

            set_temporal_lifecycle(
                db, tenant_id, str(run["run_id"]), workflow_id, lifecycle_status,
            )
        run_id = str(run["run_id"])
        for event in audit_events or []:
            record_event(
                db,
                tenant_id=tenant_id,
                user_id=event.get("actor") or None,
                action=str(event["action"]),
                resource_type="collaboration_run",
                resource_id=run_id,
                details=event.get("details") or {},
                dedupe_key=str(event.get("key") or ""),
            )
        db.commit()
    finally:
        db.close()
    return version


@activity.defn(name="mark_collaboration_workflow_failed")
def mark_collaboration_workflow_failed(tenant_id: str, run_id: str, workflow_id: str,
                                      error: str) -> None:
    """Record non-retryable workflow failures for operational visibility."""
    from services.api import database
    from services.api.collaboration_store import set_temporal_lifecycle

    db = database.connect(tenant_id)
    try:
        set_temporal_lifecycle(db, tenant_id, run_id, workflow_id, "FAILED", error=error[:2000])
        db.commit()
    finally:
        db.close()
