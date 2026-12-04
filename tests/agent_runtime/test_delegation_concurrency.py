"""Concurrency and idempotency of child run creation, against a real PostgreSQL.

``create_child_run`` is the one place where a duplicate means a duplicated
billed Agent run, so its correctness cannot be argued from a mock: two callers
that both observe "no existing row" must still end up with one row. These tests
deliberately drive 20 threads over 20 independent database connections so the
unique index, not the application, settles the race.

Run with a live test database (the session fixture in ``tests/conftest.py``
creates and migrates one). ``IPX_UNIT_ONLY=1`` would skip the database and make
these tests meaningless, so they assert against real rows.
"""

from __future__ import annotations

import concurrent.futures
import uuid

import pytest

from services.agent_runtime.delegation import (
    DelegateStepError,
    create_child_run,
    resolve_agent_version,
)

# Enough contenders that the "both saw nothing, both insert" window is actually
# exercised rather than merely possible.
CONTENDERS = 20


def _seed_agent(db, tenant_id: str, user_id: str, name: str) -> str:
    """Create an Agent with an immutable version already minted.

    Versioning it up front keeps ``resolve_agent_version`` a pure read during the
    concurrent section, so the test measures child run creation and not version
    minting.
    """
    agent_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_definitions(id,tenant_id,created_by,name,description) "
        "VALUES(?,?,?,?,?)",
        (agent_id, tenant_id, user_id, name, "并发测试 Agent"),
    )
    db.commit()
    version_id = resolve_agent_version(db, tenant_id, agent_id)
    assert version_id, "seeded Agent must have an immutable version"
    return agent_id


def _seed_parent_run(db, tenant_id: str, user_id: str, agent_id: str) -> str:
    """A root run: its own root_run_id, depth 0, no parent."""
    conversation_id, run_id = str(uuid.uuid4()), str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
        "VALUES(?,?,?,?,?)",
        (conversation_id, tenant_id, user_id, None, "并发测试"),
    )
    db.execute(
        "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,conversation_id,question,status,"
        "allowed_tools,max_risk_level,root_run_id,delegation_depth,sandbox_profile) "
        "VALUES(?,?,?,?,?,?,'running',?,'CRITICAL',?,0,'standard')",
        (run_id, tenant_id, user_id, agent_id, conversation_id, "并发测试父任务", [], run_id),
    )
    db.commit()
    return run_id


def _create(tenant_id: str, user_id: str, **kwargs) -> tuple[str, bool]:
    """One independent connection and transaction per caller.

    A single shared connection would serialise every call and prove nothing about
    the unique index. Each thread commits its own work so the loser can observe
    the winner's row.
    """
    from services.api import database

    db = database.connect(tenant_id)
    try:
        run_id, created = create_child_run(db, tenant_id=tenant_id, user_id=user_id, **kwargs)
        db.commit()
        return run_id, created
    finally:
        db.close()


def _count_children(tenant_id: str, parent_run_id: str) -> int:
    from services.api import database

    db = database.connect(tenant_id)
    try:
        row = db.execute(
            "SELECT COUNT(*) AS total FROM agent_runs WHERE tenant_id=? AND parent_run_id=?",
            (tenant_id, parent_run_id),
        ).fetchone()
        return int(row["total"])
    finally:
        db.close()


def test_twenty_concurrent_creations_yield_exactly_one_child_run():
    from conftest import register_account

    account = register_account("Child Run Concurrency Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        agent_id = _seed_agent(db, tenant_id, user_id, "Worker A")
        parent_run_id = _seed_parent_run(db, tenant_id, user_id, agent_id)
        root_run_id = parent_run_id
    finally:
        db.close()

    key = dict(
        parent_run_id=parent_run_id,
        root_run_id=root_run_id,
        delegation_step_id="step-concurrent",
        child_sequence=0,
        target_agent_id=agent_id,
        kb_id=None,
        task="并发创建同一个子运行",
        depth=1,
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONTENDERS) as pool:
        results = list(pool.map(lambda _: _create(tenant_id, user_id, **key), range(CONTENDERS)))

    run_ids = {run_id for run_id, _created in results}
    assert len(run_ids) == 1, f"expected one child run, got {sorted(run_ids)}"
    created_flags = [created for _run_id, created in results]
    assert sum(created_flags) == 1, "exactly one caller may report having created the row"
    assert _count_children(tenant_id, parent_run_id) == 1


def test_repeated_creation_returns_the_same_run_id():
    from conftest import register_account

    account = register_account("Child Run Replay Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        agent_id = _seed_agent(db, tenant_id, user_id, "Worker B")
        parent_run_id = _seed_parent_run(db, tenant_id, user_id, agent_id)
    finally:
        db.close()

    key = dict(
        parent_run_id=parent_run_id,
        root_run_id=parent_run_id,
        delegation_step_id="step-replay",
        child_sequence=0,
        target_agent_id=agent_id,
        kb_id=None,
        task="重复请求",
        depth=1,
    )
    first_id, first_created = _create(tenant_id, user_id, **key)
    second_id, second_created = _create(tenant_id, user_id, **key)

    assert first_id == second_id
    assert first_created is True
    assert second_created is False
    assert _count_children(tenant_id, parent_run_id) == 1


def test_distinct_child_sequences_create_distinct_runs():
    from conftest import register_account

    account = register_account("Child Sequence Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        agent_id = _seed_agent(db, tenant_id, user_id, "Worker C")
        parent_run_id = _seed_parent_run(db, tenant_id, user_id, agent_id)
    finally:
        db.close()

    ids = set()
    for sequence in range(3):
        run_id, created = _create(
            tenant_id, user_id,
            parent_run_id=parent_run_id,
            root_run_id=parent_run_id,
            delegation_step_id="step-seq",
            child_sequence=sequence,
            target_agent_id=agent_id,
            kb_id=None,
            task=f"子任务 {sequence}",
            depth=1,
        )
        assert created is True
        ids.add(run_id)

    assert len(ids) == 3
    assert _count_children(tenant_id, parent_run_id) == 3


def test_distinct_parents_may_reuse_the_same_sequence():
    from conftest import register_account

    account = register_account("Child Parent Scope Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        agent_id = _seed_agent(db, tenant_id, user_id, "Worker D")
        parent_a = _seed_parent_run(db, tenant_id, user_id, agent_id)
        parent_b = _seed_parent_run(db, tenant_id, user_id, agent_id)
    finally:
        db.close()

    ids = set()
    for parent in (parent_a, parent_b):
        run_id, created = _create(
            tenant_id, user_id,
            parent_run_id=parent,
            root_run_id=parent,
            delegation_step_id="step-shared",
            child_sequence=0,
            target_agent_id=agent_id,
            kb_id=None,
            task="不同父运行的同一个序号",
            depth=1,
        )
        assert created is True
        ids.add(run_id)

    assert len(ids) == 2
    assert _count_children(tenant_id, parent_a) == 1
    assert _count_children(tenant_id, parent_b) == 1


def test_child_runs_are_tenant_isolated():
    """A parent in tenant A can never be used to create a child in tenant B."""
    from conftest import register_account

    owner = register_account("Lineage Owner Tenant")
    intruder = register_account("Lineage Intruder Tenant")
    owner_tenant, owner_user = owner["user"]["tenant_id"], owner["user"]["id"]
    intruder_tenant, intruder_user = intruder["user"]["tenant_id"], intruder["user"]["id"]

    from services.api import database

    db = database.connect(owner_tenant)
    try:
        agent_id = _seed_agent(db, owner_tenant, owner_user, "Worker E")
        parent_run_id = _seed_parent_run(db, owner_tenant, owner_user, agent_id)
    finally:
        db.close()

    # The intruder names the owner's parent run and agent. Rejection can happen
    # at any layer (version resolution, the tenant-scoped Agent reference, or the
    # parent lineage reference) — the requirement is only that it is refused and
    # that no run row survives, so the assertion is on outcome, not on which
    # guard fired.
    with pytest.raises(Exception):
        _create(
            intruder_tenant, intruder_user,
            parent_run_id=parent_run_id,
            root_run_id=parent_run_id,
            delegation_step_id="step-cross-tenant",
            child_sequence=0,
            target_agent_id=agent_id,
            kb_id=None,
            task="跨租户委派",
            depth=1,
        )

    assert _count_children(owner_tenant, parent_run_id) == 0
    assert _count_children(intruder_tenant, parent_run_id) == 0


def test_database_rejects_a_cross_tenant_parent_link():
    """The lineage foreign key itself must refuse a foreign parent.

    The previous test proves the application refuses a cross-tenant delegation.
    This one goes around the application and issues the INSERT directly, so a
    regression that loosens the Python checks cannot quietly reopen the hole:
    the ``fk_agent_runs_parent_tenant`` constraint added in V099 has to hold.
    """
    from conftest import register_account

    owner = register_account("FK Owner Tenant")
    intruder = register_account("FK Intruder Tenant")
    owner_tenant, owner_user = owner["user"]["tenant_id"], owner["user"]["id"]
    intruder_tenant, intruder_user = intruder["user"]["tenant_id"], intruder["user"]["id"]

    from services.api import database

    db = database.connect(owner_tenant)
    try:
        owner_agent = _seed_agent(db, owner_tenant, owner_user, "Owner Worker")
        owner_parent = _seed_parent_run(db, owner_tenant, owner_user, owner_agent)
    finally:
        db.close()

    db = database.connect(intruder_tenant)
    try:
        # Everything the intruder's row needs, except the parent: its own Agent,
        # its own version, its own conversation. Only parent_run_id points outside.
        intruder_agent = _seed_agent(db, intruder_tenant, intruder_user, "Intruder Worker")
        version_id = resolve_agent_version(db, intruder_tenant, intruder_agent)
        conversation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) "
            "VALUES(?,?,?,?,?)",
            (conversation_id, intruder_tenant, intruder_user, None, "越权血缘"),
        )
        with pytest.raises(Exception) as failure:
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,agent_version_id,"
                "conversation_id,question,status,allowed_tools,max_risk_level,parent_run_id,"
                "root_run_id,delegation_step_id,child_sequence,delegation_depth,sandbox_profile) "
                "VALUES(?,?,?,?,?,?,?,'queued',?,'MEDIUM',?,?,?,?,?,'restricted')",
                (
                    str(uuid.uuid4()), intruder_tenant, intruder_user, intruder_agent,
                    version_id, conversation_id, "越权血缘", [], owner_parent,
                    owner_parent, "step-fk", 0, 1,
                ),
            )
        db.rollback()
        text = str(failure.value).lower()
        assert "fk_agent_runs_parent_tenant" in text or "foreign key" in text, text
    finally:
        db.close()


def test_replay_with_a_different_agent_version_is_rejected():
    """The same idempotency key must never silently return a run of another version."""
    from conftest import register_account

    account = register_account("Version Binding Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        agent_id = _seed_agent(db, tenant_id, user_id, "Worker F")
        parent_run_id = _seed_parent_run(db, tenant_id, user_id, agent_id)
        first_version = resolve_agent_version(db, tenant_id, agent_id)

        run_id, created = create_child_run(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            parent_run_id=parent_run_id,
            root_run_id=parent_run_id,
            delegation_step_id="step-version",
            child_sequence=0,
            target_agent_id=agent_id,
            kb_id=None,
            task="版本绑定",
            depth=1,
            agent_version_id=first_version,
        )
        db.commit()
        assert created is True

        other_version = str(uuid.uuid4())
        with pytest.raises(DelegateStepError) as failure:
            create_child_run(
                db,
                tenant_id=tenant_id,
                user_id=user_id,
                parent_run_id=parent_run_id,
                root_run_id=parent_run_id,
                delegation_step_id="step-version",
                child_sequence=0,
                target_agent_id=agent_id,
                kb_id=None,
                task="版本绑定",
                depth=1,
                agent_version_id=other_version,
            )
        assert "Agent version" in str(failure.value)

        # The rejected call must not have created a second run or altered the first.
        assert _count_children(tenant_id, parent_run_id) == 1
        row = db.execute(
            "SELECT agent_version_id FROM agent_runs WHERE id=? AND tenant_id=?",
            (run_id, tenant_id),
        ).fetchone()
        assert str(row["agent_version_id"]) == first_version
    finally:
        db.close()


def test_child_run_binds_an_immutable_agent_version():
    from conftest import register_account

    account = register_account("Version Snapshot Tenant")
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    from services.api import database

    db = database.connect(tenant_id)
    try:
        agent_id = _seed_agent(db, tenant_id, user_id, "Worker G")
        parent_run_id = _seed_parent_run(db, tenant_id, user_id, agent_id)
        run_id, created = create_child_run(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            parent_run_id=parent_run_id,
            root_run_id=parent_run_id,
            delegation_step_id="step-bind",
            child_sequence=0,
            target_agent_id=agent_id,
            kb_id=None,
            task="绑定版本",
            depth=1,
        )
        db.commit()
        assert created is True

        row = db.execute(
            "SELECT agent_version_id,root_run_id,parent_run_id,delegation_step_id,"
            "child_sequence,delegation_depth,sandbox_profile FROM agent_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        assert row["agent_version_id"], "child run must record the version it ran with"
        assert str(row["root_run_id"]) == parent_run_id
        assert str(row["parent_run_id"]) == parent_run_id
        assert str(row["delegation_step_id"]) == "step-bind"
        assert int(row["child_sequence"]) == 0
        assert int(row["delegation_depth"]) == 1
        assert str(row["sandbox_profile"]) == "restricted"
    finally:
        db.close()
