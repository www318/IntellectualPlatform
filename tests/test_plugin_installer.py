"""PLG-03：安装任务队列与安装流水线（真库）。

覆盖：入队幂等、认领互斥、租约过期重认领、失败重试上限、取消、
zip 安装、zip-slip 拒绝、digest 不符不留目录、清单安装、卸载清理。
"""
from __future__ import annotations

import json
import uuid
import zipfile
from pathlib import Path

import pytest

from services.api import database
from packages.plugin_spec import PluginPackageManifest
from services.plugin_platform import jobs as job_queue
from services.plugin_platform import registry
from services.plugin_platform.installer import (
    InstallContext,
    InstallerError,
    install,
    uninstall,
)


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("Plugin Installer Tenant")
    yield account["user"]["tenant_id"]
    account["tenant_id"] = account["user"]["tenant_id"]


def _connect(tenant_id: str):
    return database.connect(tenant_id)


def _plugin_and_version(db, tenant_id: str, key: str = "acme.demo") -> tuple[str, str]:
    plugin_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO plugins(id,tenant_id,key,name,kind,version) "
        "VALUES(?,?,?,'Demo','product','1.0.0')",
        (plugin_id, tenant_id, key),
    )
    manifest = PluginPackageManifest.from_dict(_manifest_payload(key))
    version = registry.register_version(
        db, tenant_id=tenant_id, plugin_id=plugin_id,
        manifest=manifest, digest=manifest.digest(),
    )
    db.commit()
    return plugin_id, version["id"]


def _manifest_payload(key: str = "acme.demo") -> dict:
    return {
        "key": key,
        "name": "Demo",
        "version": "1.0.0",
        "type": "tool",
        "runtime": "process",
        "entrypoint": ["python", "main.py"],
        "permissions": [],
        "config_schema": {"type": "object", "additionalProperties": False},
    }


def _context(tenant_id: str, tmp_path: Path) -> InstallContext:
    data_dir = tmp_path / "plugins"
    data_dir.mkdir(parents=True, exist_ok=True)
    return InstallContext(tenant_id=tenant_id, data_dir=data_dir)


def _enqueue(db, tenant_id: str, plugin_id: str, version_id: str,
             action: str = "install", key: str | None = None):
    job, created = job_queue.enqueue_job(
        db, tenant_id=tenant_id, plugin_id=plugin_id, version_id=version_id,
        action=action, idempotency_key=key or f"{action}:{plugin_id}:{uuid.uuid4().hex}",
    )
    db.commit()
    return job, created


# ---------------------------------------------------------------------------
# 队列语义
# ---------------------------------------------------------------------------

def test_enqueue_idempotent(tenant):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        first, created_first = _enqueue(
            db, tenant, plugin_id, version_id, key="fixed-key",
        )
        second, created_second = _enqueue(
            db, tenant, plugin_id, version_id, key="fixed-key",
        )
    finally:
        db.close()
    assert created_first is True
    assert created_second is False
    assert first.id == second.id


def test_claim_mutual_exclusion_and_lease_expiry(tenant):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        _enqueue(db, tenant, plugin_id, version_id)

        claimed = job_queue.claim_job(db, tenant_id=tenant, worker_id="w1")
        assert claimed is not None and claimed.status == "running"
        assert claimed.attempts == 1
        # 租约内第二个 worker 认领不到。
        assert job_queue.claim_job(db, tenant_id=tenant, worker_id="w2") is None

        # 过期租约可被重新认领（模拟 w1 崩溃）。
        db.execute(
            "UPDATE plugin_install_jobs SET lease_until = now() - interval '1 minute' "
            "WHERE id=?",
            (claimed.id,),
        )
        db.commit()
        reclaimed = job_queue.claim_job(db, tenant_id=tenant, worker_id="w2")
        assert reclaimed is not None and reclaimed.id == claimed.id
        assert reclaimed.attempts == 2
    finally:
        db.close()


def test_fail_retry_then_terminal(tenant):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        job_queue.claim_job(db, tenant_id=tenant, worker_id="w1")

        # 可重试失败：退回 queued（带退避租约）。
        outcome = job_queue.fail_job(
            db, job.id, tenant_id=tenant, error="transient",
        )
        assert outcome == "queued"
        reloaded = job_queue.get_job(db, tenant, job.id)
        assert reloaded.status == "queued"
        assert reloaded.attempts == 1

        # 重新认领（租约在退避窗口内，手动回拨），直到超过 max_attempts。
        for _ in range(3):
            db.execute(
                "UPDATE plugin_install_jobs SET lease_until = now() - interval '1 minute' "
                "WHERE id=?",
                (job.id,),
            )
            db.commit()
            claimed = job_queue.claim_job(db, tenant_id=tenant, worker_id="w1")
            if not claimed:
                break
            outcome = job_queue.fail_job(
                db, job.id, tenant_id=tenant, error="still failing",
            )
        final = job_queue.get_job(db, tenant, job.id)
        assert final.status == "failed"
        assert final.attempts == final.max_attempts
        assert final.error == "still failing"
    finally:
        db.close()


def test_non_retryable_fails_immediately(tenant):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        job_queue.claim_job(db, tenant_id=tenant, worker_id="w1")
        outcome = job_queue.fail_job(
            db, job.id, tenant_id=tenant,
            error="digest mismatch", retryable=False,
        )
        assert outcome == "failed"
        assert job_queue.get_job(db, tenant, job.id).status == "failed"
    finally:
        db.close()


def test_cancel_queued_job(tenant):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        assert job_queue.cancel_job(db, job.id, tenant_id=tenant) is True
        assert job_queue.get_job(db, tenant, job.id).status == "cancelled"
        # 已取消的不能再取消。
        assert job_queue.cancel_job(db, job.id, tenant_id=tenant) is False
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 安装流水线
# ---------------------------------------------------------------------------

def _write_package(root: Path, key: str = "acme.demo") -> Path:
    package = root / "pkg"
    package.mkdir(parents=True, exist_ok=True)
    (package / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (package / "ipx-plugin.json").write_text(
        json.dumps(_manifest_payload(key)), encoding="utf-8",
    )
    archive = root / "plugin.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        for path in package.rglob("*"):
            if path.is_file():
                bundle.write(path, path.relative_to(package))
    return archive


def _sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_install_zip_package(tenant, tmp_path):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        context = _context(tenant, tmp_path)
        # 制品必须位于数据目录内（artifact_ref 是 data_dir 相对路径）。
        archive = _write_package(context.data_dir)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)

        result = install(
            db, context, job,
            artifact_ref=str(archive.relative_to(context.data_dir)),
            expected_digest=_sha256(archive),
        )
        assert result["version"] == "1.0.0"
        target = context.data_dir / "acme.demo" / "1.0.0"
        assert (target / "main.py").exists()
        assert (target / "ipx-plugin.json").exists()

        version = registry.get_version(db, tenant, version_id)
        assert version["status"] == "installed"
        plugin_row = db.execute(
            "SELECT runtime_kind FROM plugins WHERE id=?", (plugin_id,),
        ).fetchone()
        assert plugin_row["runtime_kind"] == "process"
    finally:
        db.close()


def test_install_rejects_digest_mismatch(tenant, tmp_path):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        context = _context(tenant, tmp_path)
        archive = _write_package(context.data_dir)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        with pytest.raises(InstallerError) as excinfo:
            install(
                db, context, job,
                artifact_ref=str(archive.relative_to(context.data_dir)),
                expected_digest="0" * 64,
            )
        assert excinfo.value.retryable is False
        # 不留插件目录、版本不转 installed。
        assert not (context.data_dir / "acme.demo" / "1.0.0").exists()
        assert registry.get_version(db, tenant, version_id)["status"] == "validated"
    finally:
        db.close()


def test_install_rejects_zip_slip(tenant, tmp_path):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        context = _context(tenant, tmp_path)
        archive = context.data_dir / "evil.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("main.py", "print('ok')")
            bundle.writestr("../../escape.txt", "pwned")
            bundle.writestr("/abs.txt", "pwned")
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        with pytest.raises(InstallerError) as excinfo:
            install(db, context, job,
                    artifact_ref=str(archive.relative_to(context.data_dir)))
        assert excinfo.value.retryable is False
        assert "escapes" in str(excinfo.value)
        assert not (tmp_path / "escape.txt").exists()
    finally:
        db.close()


def test_install_without_artifact_is_manifest_only(tenant, tmp_path):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        context = _context(tenant, tmp_path)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        result = install(db, context, job)
        assert result["artifact"] == ""
        assert registry.get_version(db, tenant, version_id)["status"] == "installed"
    finally:
        db.close()


def test_uninstall_revokes_and_cleans(tenant, tmp_path):
    db = _connect(tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        context = _context(tenant, tmp_path)
        install_job, _ = _enqueue(db, tenant, plugin_id, version_id)
        install(db, context, install_job)
        # 清单安装不建目录；这里模拟「已部署的插件目录」验证卸载清理。
        target = context.data_dir / "acme.demo" / "1.0.0"
        target.mkdir(parents=True)
        (target / "main.py").write_text("print('ok')\n", encoding="utf-8")
        assert target.exists()

        remove_job, _ = _enqueue(
            db, tenant, plugin_id, version_id, action="uninstall",
        )
        result = uninstall(db, context, remove_job)
        assert result["removed"] is True
        assert not target.exists()
        assert registry.get_version(db, tenant, version_id)["status"] == "revoked"
    finally:
        db.close()


def test_cross_tenant_job_isolation(tenant):
    from conftest import register_account

    other = register_account("Other Installer Tenant")
    other_tenant = other["user"]["tenant_id"]
    db = _connect(tenant)
    other_db = _connect(other_tenant)
    try:
        plugin_id, version_id = _plugin_and_version(db, tenant)
        job, _ = _enqueue(db, tenant, plugin_id, version_id)
        # 另一个租户看不到、认领不到这个 job。
        assert job_queue.get_job(other_db, other_tenant, job.id) is None
        assert job_queue.claim_job(other_db, tenant_id=other_tenant,
                                   worker_id="w1") is None
        # 用别人的租户上下文按 id 操作也不生效。
        assert job_queue.cancel_job(other_db, job.id,
                                    tenant_id=other_tenant) is False
        assert job_queue.get_job(db, tenant, job.id).status == "queued"
    finally:
        db.close()
        other_db.close()
