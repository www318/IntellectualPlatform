"""Bundle capability capture must release its agent_runs row before lease renewal."""
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from conftest import register_account


def test_prepare_bundle_releases_the_agent_runs_row_before_lease_renewal():
    from services.agent_runtime.run.bundle import prepare_bundle
    from services.agent_runtime.run.helpers import RESUME_LEASE
    from services.agent_runtime.run.lease import RunLease
    from services.api import database

    database.initialize()
    account = register_account("Bundle Commit", email=f"bundle-{uuid.uuid4().hex[:8]}@example.test")
    tenant = account["user"]["tenant_id"]
    user = account["user"]["id"]
    run_id = str(uuid.uuid4())
    owner = "resume:test"
    db = database.connect(tenant)
    events: list[dict] = []
    try:
        agent = db.execute(
            "SELECT id FROM agent_definitions WHERE tenant_id=? AND name='Knowledge Assistant'",
            (tenant,),
        ).fetchone()
        assert agent is not None
        db.execute(
            "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,question,status,"
            "resume_owner,lease_generation,resume_lease_expires_at) "
            "VALUES(?,?,?,?,?,'running',?,?,?)",
            (run_id, tenant, user, str(agent["id"]), "hello", owner, 1,
             datetime.now(UTC) + RESUME_LEASE),
        )
        db.commit()

        async def emit(event):
            events.append(event)

        asyncio.run(prepare_bundle(
            db,
            auth={"tenant": tenant, "sub": user},
            agent_id=str(agent["id"]),
            conversation_id="",
            run_id=run_id,
            question="hello",
            project_id=None,
            harness_kind="classic",
            skill_selection=None,
            chat_client=SimpleNamespace(model="fake-model"),
            chat_attachments=[],
            emit=emit,
        ))
        lease = RunLease(tenant_id=tenant, run_id=run_id, owner=owner, generation=1)

        async def renew():
            await lease.renew(force=True)

        # Before the fix this await blocks on the row lock held by `db`.
        asyncio.run(asyncio.wait_for(renew(), timeout=2.0))
        assert lease.lost is False
    finally:
        db.close()

    check = database.connect(tenant)
    try:
        row = check.execute(
            "SELECT capability_snapshot_json,resume_lease_expires_at FROM agent_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        assert row is not None and row["capability_snapshot_json"]
        assert row["resume_lease_expires_at"] is not None
    finally:
        check.close()
