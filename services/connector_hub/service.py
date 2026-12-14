"""数据源管理与同步编排。"""
from __future__ import annotations

import os
from dataclasses import dataclass

from packages.connector_hub.engine import SyncEngine
from packages.connector_hub.models import ConnectorError, SyncReport
from packages.connector_hub.registry import ConnectorRegistry, builtin_registry
from services import metrics
from services.connector_hub import repository
from services.connector_hub.sinks import DatabaseSink, DatabaseStateStore


class DataSourceNotFound(ValueError):
    pass


class SyncSkipped(RuntimeError):
    pass


@dataclass
class SyncOutcome:
    run_id: str
    status: str
    report: SyncReport


def _registry() -> ConnectorRegistry:
    """内置注册表 + Browser Runtime 抓取器注入（Web Connector 不反向依赖 services）。"""
    from services.connector_hub.browser_fetcher import BrowserRuntimeFetcher

    return builtin_registry(web_fetcher=BrowserRuntimeFetcher())


def create_data_source(
    db,
    tenant_id: str,
    user_id: str,
    *,
    name: str,
    kind: str,
    config: dict,
    knowledge_base_id: str,
    sync_mode: str = "incremental",
    schedule: str = "manual",
) -> dict:
    name = name.strip()
    if not name:
        raise ValueError("data source name is required")
    if kind not in _registry().kinds():
        raise ConnectorError(f"unsupported connector kind: {kind}")
    if sync_mode not in {"full", "incremental"}:
        raise ValueError("sync_mode must be full or incremental")
    knowledge_base = db.execute(
        "SELECT id FROM knowledge_bases WHERE id=? AND tenant_id=?",
        (knowledge_base_id, tenant_id),
    ).fetchone()
    if not knowledge_base:
        raise DataSourceNotFound("knowledge base not found")
    return repository.create_data_source(
        db, tenant_id, user_id,
        name=name, kind=kind, config=config or {},
        knowledge_base_id=knowledge_base_id, sync_mode=sync_mode, schedule=schedule,
    )


def update_data_source(db, tenant_id: str, data_source_id: str, **fields) -> dict:
    if fields.get("status") and fields["status"] not in {"active", "paused"}:
        raise ValueError("status must be active or paused")
    source = repository.update_data_source(db, tenant_id, data_source_id, **fields)
    if source is None:
        raise DataSourceNotFound("data source not found")
    return source


def delete_data_source(db, tenant_id: str, data_source_id: str) -> None:
    if not repository.delete_data_source(db, tenant_id, data_source_id):
        raise DataSourceNotFound("data source not found")


def run_sync(
    db,
    tenant_id: str,
    data_source_id: str,
    *,
    connector=None,
    sink=None,
    checkpoint_every: int | None = None,
    event_publisher=None,
) -> SyncOutcome:
    source = repository.get_data_source(db, tenant_id, data_source_id)
    if source is None:
        raise DataSourceNotFound("data source not found")
    if source["status"] == "paused":
        raise SyncSkipped("data source is paused")

    run_id = repository.start_run(db, tenant_id, data_source_id)
    try:
        credentials: dict[str, str] = {}
        oauth_connection_id = str(source["config"].get("oauth_connection_id") or "")
        if oauth_connection_id:
            from services.connector_hub import oauth_service

            credentials["access_token"] = oauth_service.access_token(db, tenant_id, oauth_connection_id)
        connector = connector or _registry().create(source["kind"], source["config"], credentials)
        sink = sink or DatabaseSink(db, tenant_id, source, publisher=event_publisher)
        engine = SyncEngine(
            connector,
            DatabaseStateStore(db, tenant_id, data_source_id),
            sink,
            checkpoint_every=checkpoint_every or int(os.getenv("IPX_CONNECTOR_CHECKPOINT_EVERY", "1")),
        )
        report = engine.run(data_source_id)
        if report.failed == 0:
            status = "succeeded"
        elif report.added + report.modified + report.deleted:
            status = "partial"
        else:
            status = "failed"
        error = "; ".join(report.errors)
        repository.finish_run(db, tenant_id, run_id, status, report, error)
        repository.record_sync_result(
            db, tenant_id, data_source_id,
            "error" if status == "failed" else "active",
            error,
        )
        metrics.inc("ipx_connector_sync_total", {"status": status})
        metrics.observe("ipx_connector_sync_seconds", report.duration_ms / 1000.0)
        for name in ("added", "modified", "deleted", "skipped", "failed"):
            value = getattr(report, name)
            if value:
                metrics.inc("ipx_connector_resources_total", {"change": name}, value)
        return SyncOutcome(run_id=run_id, status=status, report=report)
    except Exception as error:
        metrics.inc("ipx_connector_sync_total", {"status": "exception"})
        # 连接器/Sink 可能已让事务进入 aborted 状态；先回滚才能记录失败。
        try:
            db.rollback()
        except Exception:
            pass
        repository.finish_run(db, tenant_id, run_id, "failed", SyncReport(data_source_id=data_source_id), str(error))
        repository.record_sync_result(db, tenant_id, data_source_id, "error", str(error))
        raise
