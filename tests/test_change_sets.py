"""Change sets: run-scoped file writes and per-file human decisions."""
from __future__ import annotations

import uuid

from conftest import register_account
from services.agent_runtime import changes
from services.api import database


def test_records_writes_and_keeps_the_decision():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        changes.record_local_write(
            db, tenant_id, run_id, user_id,
            {"path": "src/login.tsx", "created": False, "bytes": 42, "backup": "/tmp/backup"},
        )
        # 同一路径的第二次写入收敛成一行，并重新回到待审。
        changes.record_local_write(
            db, tenant_id, run_id, user_id,
            {"path": "src/login.tsx", "created": False, "bytes": 64, "backup": "/tmp/backup-2"},
        )
        view = changes.load_change_set(db, tenant_id, run_id)
        assert view["status"] == "pending"
        assert len(view["files"]) == 1
        file = view["files"][0]
        assert file["path"] == "src/login.tsx"
        assert file["bytes"] == 64
        assert changes.change_set_file_run(db, tenant_id, file["id"]) == run_id

        changes.decide_file(db, tenant_id, file["id"], user_id, "rejected", "颜色不对")
        decided = changes.load_change_set(db, tenant_id, run_id)
        assert decided["status"] == "rejected"
        assert decided["files"][0]["decision"] == "rejected"
        assert decided["files"][0]["note"] == "颜色不对"
    finally:
        db.close()


def test_an_unknown_run_has_no_change_set():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    db = database.connect(tenant_id)
    try:
        view = changes.load_change_set(db, tenant_id, str(uuid.uuid4()))
        assert view["status"] == "none"
        assert view["files"] == []
    finally:
        db.close()


def test_device_result_records_writes_and_command_changes():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        changes.record_device_result(
            db, tenant_id, run_id, user_id, "local_write_file",
            {"path": "src/a.py", "created": False, "bytes": 10, "backup": "backup-a"},
        )
        command = {
            "stdout": "done",
            "git_changes": [{"path": "notes/todo.md", "created": True, "status": "untracked"}],
        }
        changes.record_device_result(
            db, tenant_id, run_id, user_id, "local_run_command", command,
        )
        # 记账字段被吃掉，避免作为观察回给模型。
        assert "git_changes" not in command
        view = changes.load_change_set(db, tenant_id, run_id)
        by_path = {item["path"]: item for item in view["files"]}
        assert by_path["src/a.py"]["backup"] == "backup-a"
        assert by_path["notes/todo.md"]["created"] is True
    finally:
        db.close()


def test_command_changes_join_the_set_without_overriding_backups():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        changes.record_local_write(
            db, tenant_id, run_id, user_id,
            {"path": "src/login.tsx", "created": False, "bytes": 42, "backup": "/tmp/backup"},
        )
        file_id = changes.load_change_set(db, tenant_id, run_id)["files"][0]["id"]
        changes.decide_file(db, tenant_id, file_id, user_id, "accepted")
        changes.record_git_changes(
            db, tenant_id, run_id, user_id,
            [
                {"path": "src/login.tsx", "created": False},
                {"path": "notes/todo.md", "created": True},
            ],
        )
        view = changes.load_change_set(db, tenant_id, run_id)
        by_path = {item["path"]: item for item in view["files"]}
        # 写入记录带真实备份，命令记录不能把它覆盖成无备份行。
        assert by_path["src/login.tsx"]["backup"] == "/tmp/backup"
        assert by_path["src/login.tsx"]["bytes"] == 42
        # 命令又改了同一个文件：之前的接受结论失效，重新回到待决。
        assert by_path["src/login.tsx"]["decision"] == "pending"
        # 命令新产生的文件也进入同一轮审阅，默认待决。
        assert by_path["notes/todo.md"]["decision"] == "pending"
        assert by_path["notes/todo.md"]["created"] is True
        assert view["status"] == "pending"
    finally:
        db.close()


def test_command_changes_are_returned_with_their_undo_basis():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,question,status,answer) "
            "VALUES(?,?,?,'x','completed','')",
            (run_id, tenant_id, user_id),
        )
        command = {
            "stdout": "done",
            "workspace_changes": [
                {"path": "made.txt", "created": True, "status": "created", "undo_basis": "none"},
            ],
        }
        returned = changes.record_device_result(
            db, tenant_id, run_id, user_id, "local_run_command", command,
        )
        # 记账字段不留在观察结果里，但会作为步骤的 changed_files 返回。
        assert "workspace_changes" not in command
        assert returned[0]["path"] == "made.txt"
        assert returned[0]["undo_basis"] == "none"

        # agent_run_steps.changed_files 是 undo_basis 的唯一来源，审阅页按路径合并。
        db.execute(
            "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,"
            "arguments_json,result_json,changed_files) VALUES(?,?,?,1,'local_run_command','completed','{}','{}',?)",
            (str(uuid.uuid4()), tenant_id, run_id,
             '[{"path": "made.txt", "backup_id": "", "undo_basis": "none"}]'),
        )
        db.commit()
        view = changes.load_change_set(db, tenant_id, run_id)
        file = next(item for item in view["files"] if item["path"] == "made.txt")
        assert file["undo_basis"] == "none"
    finally:
        db.close()


def test_decide_all_overrides_every_file_in_the_run():
    account = register_account()
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    run_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        for path in ("src/a.ts", "src/b.ts", "notes/new.md"):
            changes.record_local_write(
                db, tenant_id, run_id, user_id,
                {"path": path, "created": path.endswith(".md"), "bytes": 10, "backup": "/tmp/b"},
            )
        files = changes.load_change_set(db, tenant_id, run_id)["files"]
        changes.decide_file(db, tenant_id, files[0]["id"], user_id, "accepted")
        changes.decide_file(db, tenant_id, files[1]["id"], user_id, "rejected", "先拒绝")

        # “全部保留”覆盖已经单独处理过的文件，否则整轮结论会自相矛盾。
        assert changes.decide_all(db, tenant_id, run_id, user_id, "accepted") is True
        view = changes.load_change_set(db, tenant_id, run_id)
        assert view["status"] == "accepted"
        assert {item["decision"] for item in view["files"]} == {"accepted"}

        assert changes.decide_all(db, tenant_id, run_id, user_id, "rejected", "整轮回滚") is True
        view = changes.load_change_set(db, tenant_id, run_id)
        assert view["status"] == "rejected"
        assert {item["decision"] for item in view["files"]} == {"rejected"}
        assert all(item["note"] == "整轮回滚" for item in view["files"])

        # 没有改动记录的运行没有可撤销的内容。
        assert changes.decide_all(db, tenant_id, str(uuid.uuid4()), user_id, "rejected") is False
    finally:
        db.close()
