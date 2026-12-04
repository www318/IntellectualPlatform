"""运行时 supervisor（PLG-06）：启停、健康、重启退避、状态回写。

职责边界：

* 持有 ``plugin_runtime_instances``（V132）的唯一写入权；
* 生命周期状态经 ``lifecycle.transition`` 落 ``plugins.state``；
* 健康检查失败 → ``degraded``，连续失败达到阈值 → 重启（退避递增），
  重启耗尽 → ``failed``；
* 每个租户至多一个活动实例（partial unique index 兜底）。

worker（安装完成）与 API（手动 start/stop）都经这里操作，避免两处各写各的。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Mapping

from packages.plugin_spec import PluginPackageManifest
from services.api.database import connect
from services.plugin_platform import lifecycle, registry
from services.plugin_platform.runtime import (
    ContainerRuntime,
    Health,
    Instance,
    ProcessRuntime,
    RuntimeUnavailable,
)
from services.plugin_platform.runtime.base import RuntimeProtocol

logger = logging.getLogger("ipx.plugin.supervisor")

#: 连续健康失败达到该次数即触发重启。
HEALTH_FAILURE_THRESHOLD = int(os.getenv("IPX_PLUGIN_HEALTH_FAILURES", "3"))
#: 单实例重启预算；耗尽进入 failed。
MAX_RESTARTS = int(os.getenv("IPX_PLUGIN_MAX_RESTARTS", "5"))
#: 重启退避基数（秒），指数增长并封顶。
RESTART_BACKOFF_BASE = float(os.getenv("IPX_PLUGIN_RESTART_BACKOFF", "1"))
RESTART_BACKOFF_CAP = 60.0


class SupervisorError(RuntimeError):
    """supervisor 操作失败。"""


class PluginSupervisor:
    """按租户组织的运行时管理器。"""

    def __init__(
        self, *, data_dir: Path | str,
        process: ProcessRuntime | None = None,
        container: ContainerRuntime | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.process = process or ProcessRuntime(data_dir=self.data_dir)
        self.container = container or ContainerRuntime(
            enabled=os.getenv("IPX_PLUGIN_CONTAINER_ENABLED", "false")
            .lower() in {"1", "true", "yes"},
        )
        self._failures: dict[str, int] = {}
        self._instances: dict[str, Instance] = {}   # instance.id -> Instance

    # ------------------------------------------------------------------
    # 选择运行时
    # ------------------------------------------------------------------
    def runtime_for(self, manifest: Mapping[str, Any]) -> RuntimeProtocol:
        mode = manifest.get("runtime", "process")
        if mode == "container":
            if not self.container.enabled:
                raise RuntimeUnavailable(
                    "plugin requests the container runtime but it is disabled"
                )
            return self.container
        return self.process

    def runtime_by_mode(self, mode: str) -> RuntimeProtocol:
        if mode == "container":
            return self.container
        return self.process

    def instance_dir(self, tenant_id: str, key: str, version: str) -> Path:
        return self.data_dir / tenant_id / key / version

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    async def start(
        self, tenant_id: str, plugin_id: str, *, actor: str = "supervisor",
    ) -> Instance:
        db = connect(tenant_id)
        try:
            plugin = registry.get_plugin(db, tenant_id, plugin_id)
            if not plugin:
                raise SupervisorError("plugin not found")
            version = plugin.get("current_version")
            if not version:
                raise SupervisorError("plugin has no installed version")
            manifest = version["manifest"]
            if not isinstance(manifest, Mapping):
                manifest = json.loads(manifest)

            existing = self.active_instance(db, tenant_id, plugin_id)
            if existing and existing.state in {"ready", "starting", "degraded"}:
                return existing

            runtime = self.runtime_for(manifest)
            directory = self.instance_dir(
                tenant_id, plugin["key"], version["version"],
            )
            self._stage_package(plugin["key"], version["version"], directory)
            config_values = self._resolved_config(db, tenant_id, plugin_id)
            secrets = self._secret_refs(manifest, config_values)

            instance = await runtime.start(
                PluginPackageManifest.from_dict(manifest),
                config=config_values, instance_dir=directory, secrets=secrets,
            )
            instance.plugin_id = plugin_id
            instance.version_id = version["id"]
            instance.plugin_key = plugin["key"]
            instance.plugin_version = version["version"]
            self._instances[instance.id] = instance
            self._failures[instance.id] = 0

            self._persist_instance(db, tenant_id, instance)
            lifecycle.transition(
                db, tenant_id=tenant_id, plugin_id=plugin_id,
                to=lifecycle.PluginState.STARTING, actor=actor,
            )
            # ready 握手已完成，直接落 running。
            lifecycle.transition(
                db, tenant_id=tenant_id, plugin_id=plugin_id,
                to=lifecycle.PluginState.RUNNING, actor=actor,
            )
            db.execute(
                "UPDATE plugin_runtime_instances SET state='ready', "
                "started_at=now(), last_health_at=now() "
                "WHERE tenant_id=? AND plugin_id=? AND state='starting'",
                (tenant_id, plugin_id),
            )
            db.commit()
            return instance
        finally:
            db.close()

    async def stop(
        self, tenant_id: str, plugin_id: str, *, actor: str = "supervisor",
    ) -> None:
        db = connect(tenant_id)
        try:
            instance = self.active_instance(db, tenant_id, plugin_id)
            if not instance:
                return
            runtime = self.runtime_by_mode(instance.mode)
            instance.state = "stopping"
            db.execute(
                "UPDATE plugin_runtime_instances SET state='stopping', "
                "updated_at=now() WHERE id=?",
                (instance.id,),
            )
            db.commit()
            lifecycle.transition(
                db, tenant_id=tenant_id, plugin_id=plugin_id,
                to=lifecycle.PluginState.STOPPING, actor=actor,
            )
            try:
                await runtime.stop(instance)
            except Exception as error:  # 停止失败也必须落终态
                logger.warning("plugin stop error: %s", error)
            self._instances.pop(instance.id, None)
            self._failures.pop(instance.id, None)
            db.execute(
                "UPDATE plugin_runtime_instances SET state='stopped', "
                "stopped_at=now(), pid=NULL, updated_at=now() WHERE id=?",
                (instance.id,),
            )
            db.commit()
            lifecycle.transition(
                db, tenant_id=tenant_id, plugin_id=plugin_id,
                to=lifecycle.PluginState.STOPPED, actor=actor,
            )
        finally:
            db.close()

    async def health(self, tenant_id: str, plugin_id: str) -> Health:
        db = connect(tenant_id)
        try:
            instance = self.active_instance(db, tenant_id, plugin_id)
        finally:
            db.close()
        if not instance:
            return Health(ready=False, error="plugin is not running")
        runtime = self.runtime_by_mode(instance.mode)
        health = await runtime.health(instance)
        if not health.ready:
            await self._record_failure(tenant_id, plugin_id, instance, health.error)
        else:
            self._failures[instance.id] = 0
            db = connect(tenant_id)
            try:
                db.execute(
                    "UPDATE plugin_runtime_instances SET last_health_at=now(), "
                    "state='ready' WHERE id=?",
                    (instance.id,),
                )
                if lifecycle.get_state(db, tenant_id, plugin_id) is \
                        lifecycle.PluginState.DEGRADED:
                    lifecycle.transition(
                        db, tenant_id=tenant_id, plugin_id=plugin_id,
                        to=lifecycle.PluginState.RUNNING, actor="health",
                    )
                else:
                    db.commit()
            finally:
                db.close()
        return health

    async def _record_failure(
        self, tenant_id: str, plugin_id: str, instance: Instance, error: str,
    ) -> None:
        failures = self._failures.get(instance.id, 0) + 1
        self._failures[instance.id] = failures
        db = connect(tenant_id)
        try:
            db.execute(
                "UPDATE plugin_runtime_instances SET last_error=?, "
                "last_health_at=now(), updated_at=now() WHERE id=?",
                (error[:1000], instance.id),
            )
            db.commit()
            if failures < HEALTH_FAILURE_THRESHOLD:
                current = lifecycle.get_state(db, tenant_id, plugin_id)
                if current is lifecycle.PluginState.RUNNING:
                    lifecycle.transition(
                        db, tenant_id=tenant_id, plugin_id=plugin_id,
                        to=lifecycle.PluginState.DEGRADED, actor="health",
                        reason=error,
                    )
                else:
                    db.commit()
                return

            # 达到阈值：重启预算内退避重启，否则 failed。
            if instance.restarts >= MAX_RESTARTS:
                lifecycle.transition(
                    db, tenant_id=tenant_id, plugin_id=plugin_id,
                    to=lifecycle.PluginState.FAILED, actor="health",
                    reason=f"restart budget exhausted: {error}",
                )
                db.execute(
                    "UPDATE plugin_runtime_instances SET state='error', "
                    "last_error=?, updated_at=now() WHERE id=?",
                    (f"restart budget exhausted: {error}"[:1000], instance.id),
                )
                db.commit()
                return
            backoff = min(
                RESTART_BACKOFF_BASE * (2 ** instance.restarts),
                RESTART_BACKOFF_CAP,
            )
            db.execute(
                "UPDATE plugin_runtime_instances SET state='backoff', "
                "restarts=restarts+1, last_error=?, updated_at=now() WHERE id=?",
                (error[:1000], instance.id),
            )
            db.commit()
            try:
                from services import metrics

                metrics.inc(
                    "ipx_plugin_runtime_restarts_total",
                    {"plugin": instance.plugin_key},
                )
            except Exception:  # pragma: no cover - 遥测降级
                pass
        finally:
            db.close()

        logger.info(
            "plugin %s health failure #%s; restart #%s in %.1fs",
            instance.plugin_key, failures, instance.restarts + 1, backoff,
        )
        await asyncio.sleep(backoff)
        try:
            await self.restart(tenant_id, plugin_id)
        except Exception as restart_error:
            logger.warning("plugin restart failed: %s", restart_error)

    async def restart(
        self, tenant_id: str, plugin_id: str, *, actor: str = "supervisor",
    ) -> Instance:
        await self.stop(tenant_id, plugin_id, actor=actor)
        return await self.start(tenant_id, plugin_id, actor=actor)

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------
    def _stage_package(self, key: str, version: str, directory: Path) -> None:
        """把安装包目录（installer 解压处 ``data_dir/key/version``）同步进
        实例目录，让清单里的相对入口（如 ``["python", "main.py"]``）能以
        实例目录为 cwd 运行。包目录不存在（纯 manifest 安装 / 单测 fixture
        绝对入口）时为 no-op。
        """
        package = self.data_dir / key / version
        if package.resolve() == directory.resolve() or not package.exists():
            return
        directory.mkdir(parents=True, exist_ok=True)
        for item in package.iterdir():
            destination = directory / item.name
            if item.is_dir():
                shutil.copytree(item, destination, dirs_exist_ok=True)
            elif not destination.exists():
                shutil.copy2(item, destination)

    @staticmethod
    def _persist_instance(db, tenant_id: str, instance: Instance) -> None:
        db.execute(
            "DELETE FROM plugin_runtime_instances "
            "WHERE tenant_id=? AND plugin_id=? AND state IN ('stopped','error')",
            (tenant_id, instance.plugin_id),
        )
        db.execute(
            "INSERT INTO plugin_runtime_instances"
            "(id,tenant_id,plugin_id,version_id,mode,state,socket_path,pid,"
            " container_ref,started_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,now()) "
            "ON CONFLICT DO NOTHING",
            (
                instance.id, tenant_id, instance.plugin_id, instance.version_id,
                instance.mode, instance.state, instance.socket_path,
                instance.pid, instance.container_id,
            ),
        )
        db.commit()

    @staticmethod
    def active_instance(db, tenant_id: str, plugin_id: str) -> Instance | None:
        row = db.execute(
            "SELECT * FROM plugin_runtime_instances "
            "WHERE tenant_id=? AND plugin_id=? "
            "  AND state NOT IN ('stopped','error') "
            "ORDER BY created_at DESC LIMIT 1",
            (tenant_id, plugin_id),
        ).fetchone()
        if not row:
            return None
        return Instance(
            id=str(row["id"]),
            plugin_id=str(row["plugin_id"]),
            version_id=str(row["version_id"]),
            mode=row["mode"],
            state=row["state"],
            socket_path=row["socket_path"],
            pid=row["pid"],
            container_id=row["container_ref"],
            restarts=int(row["restarts"]),
            last_error=row["last_error"] or "",
        )

    @staticmethod
    def _resolved_config(db, tenant_id: str, plugin_id: str) -> dict[str, Any]:
        from services.plugin_platform import config as config_engine

        active = config_engine.active_config(db, tenant_id, plugin_id)
        if not active:
            return {}
        return active[1]

    @staticmethod
    def _secret_refs(
        manifest: Mapping[str, Any], values: Mapping[str, Any],
    ) -> dict[str, str]:
        """收集配置里的 ``{"$secret": NAME}`` 引用名（值在启动时展开）。"""
        from services.plugin_platform.config import SECRET_REF_KEY

        names: dict[str, str] = {}

        def walk(item: Any) -> None:
            if isinstance(item, Mapping):
                if set(item) == {SECRET_REF_KEY} and isinstance(
                    item[SECRET_REF_KEY], str,
                ):
                    names[item[SECRET_REF_KEY]] = ""
                    return
                for value in item.values():
                    walk(value)
            elif isinstance(item, list):
                for value in item:
                    walk(value)

        walk(dict(values))
        # 展开真实值：进程运行时写文件，缺省空串（由插件自行报错）。
        from services.api.secrets import secret

        return {name: secret(name, "") for name in names}


_default: PluginSupervisor | None = None


def get_supervisor() -> PluginSupervisor:
    """进程级单例（worker 与 API 进程各自持有一个）。"""
    global _default
    if _default is None:
        _default = PluginSupervisor(
            data_dir=os.getenv("IPX_PLUGIN_DATA_DIR", "data/plugins"),
        )
    return _default
