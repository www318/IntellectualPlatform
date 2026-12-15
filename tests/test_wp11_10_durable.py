from __future__ import annotations

import asyncio
import json
import uuid

from services.agent_runtime.durable import durable_executor, load_checkpoint, save_checkpoint
from services.agent_runtime.orchestrator import PlanStep, TransientToolError
from services.api import database


def _run_db(tmp_path, monkeypatch):
    database.initialize()
    tenant, user, kb, conversation, run = (str(uuid.uuid4()) for _ in range(5))
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant, "Tenant", tenant))
    db.execute("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'u@example.test','User','hash')", (user, tenant))
    db.execute("INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'Knowledge',?)", (kb, tenant, user))
    db.execute("INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,'Test')", (conversation, tenant, user, kb))
    db.execute("INSERT INTO agent_runs(id,tenant_id,user_id,knowledge_base_id,conversation_id,question,status) VALUES(?,?,?,?,?,'Question','running')", (run, tenant, user, kb, conversation))
    db.commit()
    return db, tenant, run


def test_completed_call_is_reused_and_checkpoint_is_immutable(tmp_path, monkeypatch):
    db, tenant, run = _run_db(tmp_path, monkeypatch)
    calls = []

    async def remote(step, arguments):
        calls.append(arguments)
        return {"answer": "saved"}

    step = PlanStep("step1", "crm", {"customer": "A"})
    executor = durable_executor(db, tenant, run, remote)
    assert asyncio.run(executor(step, {"customer": "A"})) == {"answer": "saved"}
    assert asyncio.run(executor(step, {"customer": "A"})) == {"answer": "saved"}
    assert len(calls) == 1
    save_checkpoint(db, tenant, run, "planner:0", "PLANNER", {"choice": "crm"})
    assert load_checkpoint(db, tenant, run, "planner:0") == {"choice": "crm"}
    try:
        save_checkpoint(db, tenant, run, "planner:0", "PLANNER", {"choice": "erp"})
    except RuntimeError:
        pass
    else:
        raise AssertionError("A saved planner decision must not change")
    db.close()


def test_interrupted_call_never_replays_automatically(tmp_path, monkeypatch):
    db, tenant, run = _run_db(tmp_path, monkeypatch)
    calls = []

    async def failed(step, arguments):
        calls.append(arguments)
        raise TimeoutError("remote result unknown")

    executor = durable_executor(db, tenant, run, failed)
    step = PlanStep("step1", "payment")
    for _ in range(2):
        try:
            asyncio.run(executor(step, {"amount": 10}))
        except TransientToolError as error:
            assert error.reason == "uncertain"
        else:
            raise AssertionError("Uncertain operations must stop")
    assert len(calls) == 1
    assert db.execute("SELECT status FROM agent_tool_executions WHERE run_id=?", (run,)).fetchone()[0] == "UNCERTAIN"
    db.close()


def test_r05_interrupted_file_write_is_verified_and_the_patch_is_not_applied_twice(tmp_path, monkeypatch):
    """A written file with a lost receipt stays uncertain until its digest is checked."""
    import hashlib

    from services.agent_runtime.durable import digest, uncertain_calls

    db, tenant, run = _run_db(tmp_path, monkeypatch)
    target = tmp_path / "public" / "index.html"
    target.parent.mkdir(parents=True)
    before = "header\ncount = count;\nfooter\n"
    after = "header\ncount = count - 1;\nfooter\n"
    target.write_text(before, encoding="utf-8")
    arguments = {
        "path": "public/index.html",
        "edits": [{"old": "count = count;", "new": "count = count - 1;"}],
    }
    step = PlanStep("write1", "local_apply_patch", arguments)
    calls = []

    async def write_then_lose_receipt(_step, got):
        calls.append(got)
        target.write_text(after, encoding="utf-8")
        raise TimeoutError("file write landed, but the receipt was not returned")

    try:
        executor = durable_executor(db, tenant, run, write_then_lose_receipt)
        try:
            asyncio.run(executor(step, arguments))
        except TransientToolError as error:
            assert error.reason == "uncertain"
        else:
            raise AssertionError("a lost write receipt must stay uncertain")
        assert calls == [arguments]
        row = db.execute(
            "SELECT id,status,tool_name,arguments_sha256,arguments_json,attempt_count,result_json "
            "FROM agent_tool_executions WHERE run_id=?",
            (run,),
        ).fetchone()
        assert row["status"] == "UNCERTAIN" and row["tool_name"] == "local_apply_patch"
        assert row["attempt_count"] == 1 and row["result_json"] in (None, "{}")
        assert row["arguments_sha256"] == digest(arguments)
        assert "count = count - 1;" in row["arguments_json"]
        assert uncertain_calls(db, tenant, run) == 1

        # "Restart": a fresh connection and executor see the same claim. They
        # must stop before the delegate, so the file and call count do not move.
        fresh = database.connect(tenant)
        try:
            again = durable_executor(fresh, tenant, run, write_then_lose_receipt)
            try:
                asyncio.run(again(step, arguments))
            except TransientToolError as error:
                assert error.reason == "uncertain"
            else:
                raise AssertionError("restart must not dispatch the uncertain write again")
            assert len(calls) == 1
            assert target.read_text(encoding="utf-8") == after
            after_bytes = target.read_bytes()
            after_sha256 = hashlib.sha256(after_bytes).hexdigest()
            assert after_sha256 == hashlib.sha256(after.encode("utf-8")).hexdigest()
            assert after_bytes.count(b"count = count - 1;") == 1
            assert after_bytes.count(b"count = count;") == 0

            # The operator compares that post-write digest with the stored
            # write, then records the reconciliation. The next pass replays
            # the saved result and still does not call the writer again.
            confirmed = {
                "path": "public/index.html",
                "bytes_after": len(after_bytes),
                "sha256": after_sha256,
            }
            fresh.execute(
                "UPDATE agent_tool_executions SET status='SUCCEEDED',result_json=?,"
                "reconciliation_outcome='succeeded',reconciliation_note=?,"
                "reconciled_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP "
                "WHERE run_id=?",
                (json.dumps(confirmed, ensure_ascii=False), "写后 SHA-256 与预期补丁结果一致", run),
            )
            fresh.commit()
            assert uncertain_calls(fresh, tenant, run) == 0
            replay = durable_executor(fresh, tenant, run, write_then_lose_receipt)
            assert asyncio.run(replay(step, arguments)) == confirmed
            assert len(calls) == 1
            assert target.read_bytes() == after_bytes
        finally:
            fresh.close()
    finally:
        db.close()


def test_every_attempt_is_counted_even_when_the_claim_is_released(tmp_path, monkeypatch):
    """可重放调用失败时释放 claim，但尝试次数不能因此归零。

    账本上的 attempt_count 是给恢复与时间线看的：如果每次重试都从 1 重新开始，
    运维就无法判断一次调用到底被投递了几次。
    """
    db, tenant, run = _run_db(tmp_path, monkeypatch)
    calls = []

    async def flaky(step, arguments):
        calls.append(arguments)
        if len(calls) == 1:
            raise TransientToolError("upstream hiccup", "transient")
        return {"ok": True}

    step = PlanStep("step1", "web_fetch", {"url": "https://example.test"})
    executor = durable_executor(db, tenant, run, flaky)
    try:
        try:
            asyncio.run(executor(step, {"url": "https://example.test"}))
        except TransientToolError:
            pass
        else:
            raise AssertionError("the first attempt must surface the transient failure")
        assert asyncio.run(executor(step, {"url": "https://example.test"})) == {"ok": True}

        row = db.execute(
            "SELECT status,attempt_count FROM agent_tool_executions WHERE run_id=?", (run,)
        ).fetchone()
        assert row["status"] == "SUCCEEDED"
        assert row["attempt_count"] == 2
        counter = db.execute(
            "SELECT state_json FROM agent_run_checkpoints "
            "WHERE run_id=? AND checkpoint_key='attempt_count:step1'",
            (run,),
        ).fetchone()
        assert counter is not None and json.loads(counter["state_json"])["count"] == 2
    finally:
        # 连接泄漏会锁住表，让后面的用例挂死。
        db.close()


def test_feishu_reply_is_not_sent_twice_after_success(tmp_path, monkeypatch):
    from services.feishu_connector import worker

    database.initialize()
    tenant = str(uuid.uuid4())
    db = database.connect()
    db.execute("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", (tenant, "Tenant", tenant))
    db.commit()
    db.close()
    monkeypatch.setattr(worker, "_tenant_access_token", lambda client: "test-token")
    calls = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"code": 0}

    class Client:
        def post(self, url, **kwargs):
            calls.append(kwargs)
            return Response()

    worker._send_reply(Client(), "message-1", "event-1", "Hello", tenant)
    worker._send_reply(Client(), "message-1", "event-1", "Hello", tenant)
    assert len(calls) == 1
    db = database.connect()
    assert db.execute("SELECT status FROM feishu_message_deliveries WHERE event_id='event-1'").fetchone()[0] == "SENT"
    db.close()


def test_remote_mcp_receives_stable_idempotency_header():
    from services.agent_runtime.durable import idempotency_key
    from services.agent_runtime.remote_mcp import RemoteMcpClient

    key = idempotency_key("tenant", "run", "step1")
    assert key == idempotency_key("tenant", "run", "step1")
    assert key != idempotency_key("tenant", "run", "step2")
    client = RemoteMcpClient("http://localhost:8201/mcp", "secret", allowed_hosts=["localhost"])
    headers = client._headers(b"{}", {"tenant_id": "tenant", "user_id": "user", "agent_id": "agent", "idempotency_key": key})
    assert headers["Idempotency-Key"] == key


def test_r05_real_process_crash_after_write_does_not_receive_the_patch_twice(tmp_path):
    """A process exit after the write leaves STARTED, not a false receipt."""
    import hashlib
    import os
    import subprocess
    import sys
    import textwrap
    from pathlib import Path

    from services.agent_runtime.durable import uncertain_calls

    db, tenant, run = _run_db(tmp_path, None)
    target = tmp_path / "public" / "index.html"
    target.parent.mkdir(parents=True)
    before = "header\ncount = count;\nfooter\n"
    after = "header\ncount = count - 1;\nfooter\n"
    target.write_text(before, encoding="utf-8")
    arguments = {
        "path": "public/index.html",
        "edits": [{"old": "count = count;", "new": "count = count - 1;"}],
    }
    script = textwrap.dedent(
        """
        import asyncio
        import json
        import os

        from services.api import database
        from services.agent_runtime.durable import durable_executor
        from services.agent_runtime.orchestrator import PlanStep, TransientToolError

        tenant = os.environ["IPX_R05_TENANT"]
        run_id = os.environ["IPX_R05_RUN"]
        target = os.environ["IPX_R05_TARGET"]
        arguments = json.loads(os.environ["IPX_R05_ARGUMENTS"])
        step = PlanStep("write1", "local_apply_patch", arguments)
        db = database.connect(tenant)
        mode = os.environ["IPX_R05_MODE"]

        if mode == "crash":
            async def write_then_crash(step, got):
                with open(target, "wb") as stream:
                    stream.write(os.environ["IPX_R05_AFTER"].encode("utf-8"))
                # No exception handler, no receipt, no finally: process dies
                # with the durable STARTED claim already committed.
                os._exit(23)
            asyncio.run(durable_executor(db, tenant, run_id, write_then_crash)(step, arguments))
        else:
            called = os.environ["IPX_R05_CALLED"]
            async def should_not_be_called(step, got):
                with open(called, "a", encoding="utf-8") as stream:
                    stream.write("delegate-called\\n")
                return {"unexpected": True}
            try:
                asyncio.run(
                    durable_executor(db, tenant, run_id, should_not_be_called)(step, arguments)
                )
            except TransientToolError as error:
                print(json.dumps({"reason": error.reason}))
            else:
                print(json.dumps({"reason": None}))
        """
    )
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update({
        "IPX_R05_TENANT": tenant,
        "IPX_R05_RUN": run,
        "IPX_R05_TARGET": str(target),
        "IPX_R05_ARGUMENTS": json.dumps(arguments, ensure_ascii=False),
        "IPX_R05_AFTER": after,
    })
    called = tmp_path / "delegate-called.txt"
    try:
        crashed = subprocess.run(
            [sys.executable, "-c", script], cwd=root,
            env={**env, "IPX_R05_MODE": "crash"},
            capture_output=True, text=True, timeout=30,
        )
        assert crashed.returncode == 23, crashed.stderr
        assert target.read_bytes() == after.encode("utf-8")
        row = db.execute(
            "SELECT status,attempt_count FROM agent_tool_executions WHERE run_id=?",
            (run,),
        ).fetchone()
        assert row["status"] == "STARTED" and row["attempt_count"] == 1
        assert uncertain_calls(db, tenant, run) == 1

        resumed = subprocess.run(
            [sys.executable, "-c", script], cwd=root,
            env={**env, "IPX_R05_MODE": "resume", "IPX_R05_CALLED": str(called)},
            capture_output=True, text=True, timeout=30,
        )
        assert resumed.returncode == 0, resumed.stderr
        assert json.loads(resumed.stdout.strip().splitlines()[-1]) == {"reason": "uncertain"}
        assert not called.exists(), "the restarted executor must stop before the delegate"
        assert target.read_bytes() == after.encode("utf-8")

        after_bytes = target.read_bytes()
        after_sha256 = hashlib.sha256(after_bytes).hexdigest()
        db.execute(
            "UPDATE agent_tool_executions SET status='SUCCEEDED',result_json=?,"
            "reconciliation_outcome='succeeded',reconciliation_note=?,"
            "reconciled_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP WHERE run_id=?",
            (
                json.dumps({
                    "path": "public/index.html",
                    "bytes_after": len(after_bytes),
                    "sha256": after_sha256,
                }, ensure_ascii=False),
                "写后 SHA-256 与预期补丁结果一致",
                run,
            ),
        )
        db.commit()
        assert uncertain_calls(db, tenant, run) == 0

        calls: list[dict] = []

        async def should_not_run(step, got):
            calls.append(got)
            return {"unexpected": True}

        replay = durable_executor(db, tenant, run, should_not_run)
        replay_result = asyncio.run(replay(PlanStep("write1", "local_apply_patch", arguments), arguments))
        assert replay_result == {
            "path": "public/index.html",
            "bytes_after": len(after_bytes),
            "sha256": after_sha256,
        }
        assert calls == [] and target.read_bytes() == after_bytes
    finally:
        db.close()
