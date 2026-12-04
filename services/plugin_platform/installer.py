"""插件安装流水线（PLG-03）。

安装是**步骤化且幂等**的：重复执行同一步骤不产生副作用。

    resolve artifact → sha256 校验 → 安全解压 → validate_package_dir
      → 版本状态 installed → 生命周期迁移 → （runtime 挂接，PLG-06）

安全边界（PLG-08 在此已落地最小集）：

* 解压防 zip-slip：目标路径必须落在插件数据目录内；
* entrypoint 由 manifest 校验层拒绝 shell 元字符，不在这里拼命令行；
* 制品摘要不匹配 → 不可重试失败，且不留版本行。

``artifact_ref`` 为空表示「仅清单安装」（无独立制品，代码由部署方提供）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from packages.plugin_spec import PluginPackageManifest, PluginSpecError, validate_package_dir
from services.plugin_platform import lifecycle, registry
from services.plugin_platform.jobs import InstallJob


class InstallerError(RuntimeError):
    """安装失败；``retryable=False`` 表示确定性失败，不应重试。"""

    def __init__(self, message: str, *, retryable: bool = True) -> None:
        super().__init__(message)
        self.retryable = retryable


#: 安装完成后的挂接点（PLG-05 状态机 / PLG-06 runtime 由 worker 注入）。
OnInstalled = Callable[[Mapping[str, Any]], None]
OnUninstalled = Callable[[Mapping[str, Any]], None]


@dataclass(slots=True)
class InstallContext:
    tenant_id: str
    data_dir: Path
    on_installed: OnInstalled | None = None
    on_uninstalled: OnUninstalled | None = None
    #: PLG-06 注入：start/stop/restart 动作的实际执行者（PluginSupervisor）。
    supervisor: Any = None


def plugin_dir(context: InstallContext, key: str, version: str) -> Path:
    return context.data_dir / key / version


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_digest(artifact: Path, expected: str) -> None:
    actual = _sha256(artifact)
    if actual != expected.lower():
        raise InstallerError(
            f"artifact digest mismatch: expected {expected}, got {actual}",
            retryable=False,
        )


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> None:
    """解压并拒绝任何越出 ``target`` 的路径（zip-slip /绝对路径 / 符号链接）。"""
    target = target.resolve()
    for member in archive.infolist():
        name = member.filename
        if not name or name.endswith("/"):
            continue
        destination = (target / name).resolve()
        if not str(destination).startswith(str(target)):
            raise InstallerError(
                f"archive member escapes the plugin directory: {name}",
                retryable=False,
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(member) as source, destination.open("wb") as out:
            shutil.copyfileobj(source, out)


def resolve_artifact(context: InstallContext, job: InstallJob,
                     artifact_ref: str, expected_digest: str) -> Path | None:
    """定位并校验制品；无制品（清单安装）返回 None。"""
    if not artifact_ref:
        return None
    # artifact_ref 是数据目录内的相对路径，禁止绝对路径与 .. 逃逸。
    candidate = (context.data_dir / artifact_ref).resolve()
    if not str(candidate).startswith(str(context.data_dir.resolve())):
        raise InstallerError(
            f"artifact_ref escapes the data directory: {artifact_ref}",
            retryable=False,
        )
    if not candidate.is_file():
        raise InstallerError(f"artifact not found: {artifact_ref}", retryable=False)
    if expected_digest:
        _verify_digest(candidate, expected_digest)
    return candidate


def install(
    db, context: InstallContext, job: InstallJob, *,
    manifest_payload: Mapping[str, Any] | None = None,
    artifact_ref: str = "", expected_digest: str = "",
) -> dict[str, Any]:
    """执行安装；``manifest_payload`` 缺省时从版本行读取。"""
    if not job.version_id:
        raise InstallerError("install job requires a version", retryable=False)
    version = registry.get_version(db, context.tenant_id, job.version_id)
    if not version:
        raise InstallerError("plugin version not found", retryable=False)
    if version["status"] == "revoked":
        raise InstallerError("plugin version is revoked", retryable=False)

    payload = dict(manifest_payload or version["manifest"])
    try:
        manifest = PluginPackageManifest.from_dict(payload)
    except PluginSpecError as error:
        raise InstallerError(
            "; ".join(error.errors), retryable=False,
        ) from None

    # 状态机：installed/stopped → validating（升级重校验），失败回写 FAILED。
    lifecycle.transition(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        to=lifecycle.PluginState.VALIDATING, actor="installer",
    )

    # 1. 制品解析与摘要校验。expected_digest 是**制品**的 sha256（上传方提供）；
    #    plugin_versions.digest 是清单摘要，二者不同，不可混用。
    artifact = resolve_artifact(
        context, job, artifact_ref or version["artifact_ref"],
        expected_digest,
    )

    # 2. 解压 / 准备插件目录。
    target = plugin_dir(context, manifest.key, manifest.version)
    if artifact and artifact.suffix == ".zip":
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(artifact) as archive:
                _safe_extract(archive, target)
        except zipfile.BadZipFile as error:
            shutil.rmtree(target, ignore_errors=True)
            raise InstallerError(
                f"invalid plugin archive: {error}", retryable=False,
            ) from None

    # 3. 有目录就必须通过包校验（入口存在、清单合法）；清单安装跳过目录检查。
    if target.exists():
        try:
            validate_package_dir(target)
        except PluginSpecError as error:
            shutil.rmtree(target, ignore_errors=True)
            raise InstallerError(
                "; ".join(error.errors), retryable=False,
            ) from None

    # 4. 版本状态 → installed（同插件旧 installed 版本自动 superseded）。
    registry.mark_status(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        version=manifest.version, status="installed",
    )
    db.execute(
        "UPDATE plugins SET runtime_kind=?, updated_at=now() "
        "WHERE id=? AND tenant_id=?",
        (manifest.runtime, job.plugin_id, context.tenant_id),
    )
    db.commit()
    # 状态机不接受 registered → installed 跨步：先 validating 再 installed
    # （已 validating / installed 时按幂等规则 no-op）。
    lifecycle.transition(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        to=lifecycle.PluginState.VALIDATING, actor="installer",
    )
    lifecycle.transition(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        to=lifecycle.PluginState.INSTALLED, actor="installer",
    )

    result = {
        "plugin_key": manifest.key,
        "version": manifest.version,
        "runtime": manifest.runtime,
        "directory": str(target) if target.exists() else "",
        "artifact": str(artifact) if artifact else "",
    }
    if context.on_installed:
        context.on_installed(result)
    return result


def uninstall(db, context: InstallContext, job: InstallJob) -> dict[str, Any]:
    """卸载：停 runtime（由 on_uninstalled 挂接）→ 版本 revoked → 删目录。"""
    version = registry.get_version(db, context.tenant_id, job.version_id) \
        if job.version_id else None
    if not version:
        raise InstallerError("plugin version not found", retryable=False)
    manifest = version["manifest"]

    # 先停 runtime（on_uninstalled 挂接），否则 running 态不允许进
    # uninstalling；停完是 stopped → uninstalling 合法。
    if context.on_uninstalled:
        context.on_uninstalled({
            "plugin_key": manifest.get("key", ""),
            "version": version["version"],
        })

    lifecycle.transition(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        to=lifecycle.PluginState.UNINSTALLING, actor="installer",
    )

    registry.mark_status(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        version=version["version"], status="revoked",
    )
    directory = plugin_dir(
        context, manifest.get("key", ""), version["version"],
    )
    if directory.exists():
        shutil.rmtree(directory, ignore_errors=True)
    # 父目录（<key>/）在没有其他版本时清掉。
    parent = directory.parent
    if parent.exists() and not any(parent.iterdir()):
        parent.rmdir()
    lifecycle.transition(
        db, tenant_id=context.tenant_id, plugin_id=job.plugin_id,
        to=lifecycle.PluginState.UNINSTALLED, actor="installer",
    )
    return {
        "plugin_key": manifest.get("key", ""),
        "version": version["version"],
        "removed": not directory.exists(),
    }


def run_action(
    db, context: InstallContext, job: InstallJob,
    *, manifest_payload: Mapping[str, Any] | None = None,
    artifact_ref: str = "", expected_digest: str = "",
) -> dict[str, Any]:
    """按 action 分发；runtime 动作经 supervisor（PLG-06 注入）。"""
    if job.action == "install":
        return install(
            db, context, job, manifest_payload=manifest_payload,
            artifact_ref=artifact_ref, expected_digest=expected_digest,
        )
    if job.action == "uninstall":
        return uninstall(db, context, job)
    if job.action in {"start", "stop", "restart", "upgrade"}:
        return _runtime_action(db, context, job)
    raise InstallerError(f"unsupported action: {job.action}", retryable=False)


def _runtime_action(db, context: InstallContext, job: InstallJob) -> dict[str, Any]:
    """start/stop/restart/upgrade：由 supervisor 执行（同步桥接 asyncio）。"""
    import asyncio

    supervisor = context.supervisor
    if supervisor is None:
        raise InstallerError(
            f"action {job.action!r} requires the plugin runtime supervisor",
            retryable=False,
        )
    try:
        if job.action in {"start", "upgrade"}:
            instance = asyncio.run(
                supervisor.start(context.tenant_id, job.plugin_id),
            )
            return {"action": job.action, "instance": instance.to_dict()}
        if job.action == "stop":
            asyncio.run(supervisor.stop(context.tenant_id, job.plugin_id))
            return {"action": "stop", "plugin_id": job.plugin_id}
        instance = asyncio.run(
            supervisor.restart(context.tenant_id, job.plugin_id),
        )
        return {"action": job.action, "instance": instance.to_dict()}
    except Exception as error:
        raise InstallerError(str(error), retryable=False) from None
