"""插件安装 worker（PLG-03）。

启动：``python -m services.plugin_platform.worker``。

RLS 约束：``plugin_install_jobs`` 是 FORCE ROW LEVEL SECURITY 表，认领前必须
注入租户上下文，因此 worker 先无租户连接拿租户清单，再逐租户认领。无
RabbitMQ 依赖——job 表本身就是队列，租约保证多 worker 不重复执行。

安装完成后的 runtime 启动（PLG-06）通过 ``hooks`` 注入；未注入时仅完成
安装/卸载的持久化动作。
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import time
from pathlib import Path

from services.api.database import connect, initialize
from services.plugin_platform import jobs as job_queue
from services.plugin_platform.installer import InstallContext, run_action

logger = logging.getLogger("ipx.plugin.worker")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))

POLL_SECONDS = float(os.getenv("IPX_PLUGIN_POLL_SECONDS", "2"))
WORKER_ID = os.getenv(
    "IPX_PLUGIN_WORKER_ID", f"{socket.gethostname()}-{os.getpid()}",
)


def _tenants() -> list[str]:
    db = connect()
    try:
        rows = db.execute("SELECT id FROM tenants").fetchall()
        return [str(row["id"]) for row in rows]
    finally:
        db.close()


def _runtime_action(tenant_id: str, action: str, info: dict) -> None:
    """安装完成拉起 runtime、卸载前停掉 runtime（PLG-06 接线）。

    ``info`` 只带 plugin_key/version（installer 的 hook 约定），这里按 key
    反查 plugin_id。worker 是同步循环，直接 asyncio.run。
    """
    db = connect(tenant_id)
    try:
        row = db.execute(
            "SELECT id FROM plugins WHERE tenant_id = ? AND key = ?",
            (tenant_id, info.get("plugin_key", "")),
        ).fetchone()
    finally:
        db.close()
    if not row:
        return
    plugin_id = str(row["id"])
    supervisor = _supervisor()
    try:
        if action == "start":
            asyncio.run(supervisor.start(tenant_id, plugin_id))
        else:
            asyncio.run(supervisor.stop(tenant_id, plugin_id))
    except Exception:
        # 安装已落库；runtime 失败由健康检查/显式 start job 兜底。
        logger.exception(
            "plugin runtime %s failed tenant=%s plugin=%s",
            action, tenant_id, plugin_id,
        )


def _context(tenant_id: str) -> InstallContext:
    data_dir = Path(
        os.getenv("IPX_PLUGIN_DATA_DIR", "data/plugins"),
    ).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    return InstallContext(
        tenant_id=tenant_id, data_dir=data_dir, supervisor=_supervisor(),
        on_installed=lambda info: _runtime_action(tenant_id, "start", info),
        on_uninstalled=lambda info: _runtime_action(tenant_id, "stop", info),
    )


_supervisor_instance = None


def _supervisor():
    from services.plugin_platform.supervisor import get_supervisor

    global _supervisor_instance
    if _supervisor_instance is None:
        _supervisor_instance = get_supervisor()
    return _supervisor_instance


def process_one(tenant_id: str) -> str | None:
    """认领并执行一个任务；返回状态或 None（无任务）。"""
    db = connect(tenant_id)
    try:
        job = job_queue.claim_job(
            db, tenant_id=tenant_id, worker_id=WORKER_ID,
        )
        if not job:
            return None
        context = _context(tenant_id)
        try:
            job_queue.update_progress(
                db, job.id, tenant_id=tenant_id,
                progress={**job.progress, "step": "running"},
            )
            result = run_action(db, context, job)
            job_queue.complete_job(
                db, job.id, tenant_id=tenant_id, result=result,
            )
            logger.info(
                "plugin job done tenant=%s action=%s plugin=%s",
                tenant_id, job.action, job.plugin_id,
            )
            return "succeeded"
        except Exception as error:
            retryable = bool(getattr(error, "retryable", True))
            outcome = job_queue.fail_job(
                db, job.id, tenant_id=tenant_id,
                error=str(error), retryable=retryable,
            )
            logger.warning(
                "plugin job failed tenant=%s action=%s outcome=%s error=%s",
                tenant_id, job.action, outcome, error,
            )
            return outcome
    finally:
        db.close()


def run_forever() -> None:
    initialize()
    logger.info("plugin worker started id=%s", WORKER_ID)
    while True:
        try:
            worked = False
            for tenant_id in _tenants():
                if process_one(tenant_id):
                    worked = True
                    # 同租户可能还有积压，继续抽。
                    while process_one(tenant_id):
                        worked = True
            if not worked:
                time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            logger.info("plugin worker stopping")
            return
        except Exception:
            logger.exception("plugin worker loop error")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    run_forever()
