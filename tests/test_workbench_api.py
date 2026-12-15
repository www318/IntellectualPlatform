"""Workbench list endpoints: personal scope, newest first, bounded page size."""
from __future__ import annotations

import uuid

from services.api import database


def _headers(account: dict) -> dict:
    return {"Authorization": f"Bearer {account['access_token']}"}


def test_conversations_and_runs_are_scoped_to_the_caller():
    from fastapi.testclient import TestClient

    from conftest import issue_token, register_account
    from services.api.main import app

    account = register_account("Workbench Tenant")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    peer_id = str(uuid.uuid4())
    db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,'peer-wb@example.test','Peer','h')",
            (peer_id, tenant_id),
        )
        kb_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,description,created_by) VALUES(?,?,'WB 知识库','',?)",
            (kb_id, tenant_id, user_id),
        )
        conversation_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title) VALUES(?,?,?,?,?)",
            (conversation_id, tenant_id, user_id, kb_id, "采购流程"),
        )
        for sequence, (role, content) in enumerate([("user", "采购流程是什么"), ("assistant", "先部门负责人审核")], start=1):
            db.execute(
                "INSERT INTO agent_messages(id,tenant_id,conversation_id,run_id,role,content,citations_json,sequence_no) "
                "VALUES(?,?,?,NULL,?,?,'[]',?)",
                (str(uuid.uuid4()), tenant_id, conversation_id, role, content, sequence),
            )
        for index, (owner, question) in enumerate([(user_id, "第一个任务"), (user_id, "第二个任务"), (peer_id, "别人的任务")]):
            db.execute(
                "INSERT INTO agent_runs(id,tenant_id,user_id,agent_id,knowledge_base_id,conversation_id,question,status,created_at) "
                "VALUES(?,?,?,?,?,?,?, 'completed', now() - make_interval(mins => ?))",
                (str(uuid.uuid4()), tenant_id, owner, None, kb_id, conversation_id if owner == user_id else None,
                 question, 10 - index),
            )
            db.execute(
                "INSERT INTO agent_run_steps(id,tenant_id,run_id,step_index,tool_name,status,arguments_json,result_json) "
                "SELECT ?, ?, id, 1, 'knowledge_search', 'completed', '{}', '{}' FROM agent_runs "
                "WHERE tenant_id=? AND user_id=? AND question=?",
                (str(uuid.uuid4()), tenant_id, tenant_id, owner, question),
            )
        db.commit()
    finally:
        db.close()

    peer_headers = {"Authorization": f"Bearer {issue_token(peer_id, tenant_id)}"}
    with TestClient(app) as client:
        conversations = client.get("/api/agent/conversations", headers=_headers(account))
        assert conversations.status_code == 200
        items = conversations.json()
        assert [item["title"] for item in items] == ["采购流程"]
        assert items[0]["last_message"] == "先部门负责人审核"
        assert items[0]["message_count"] == 2
        assert items[0]["knowledge_base_name"] == "WB 知识库"
        # The peer shares the tenant but not the conversation.
        assert client.get("/api/agent/conversations", headers=peer_headers).json() == []

        runs = client.get("/api/agent/runs", headers=_headers(account))
        assert runs.status_code == 200
        questions = [item["question"] for item in runs.json()]
        assert questions == ["第二个任务", "第一个任务"]
        assert runs.json()[0]["step_count"] == 1

        limited = client.get("/api/agent/runs?limit=1", headers=_headers(account)).json()
        assert [item["question"] for item in limited] == ["第二个任务"]
        assert client.get("/api/agent/runs?limit=0", headers=_headers(account)).status_code == 422

        peer_runs = client.get("/api/agent/runs", headers=peer_headers).json()
        assert [item["question"] for item in peer_runs] == ["别人的任务"]

        # 只有所有者能删除；删除会话会级联清掉消息与归属该会话的运行记录。
        assert client.delete(f"/api/agent/conversations/{conversation_id}",
                             headers=peer_headers).status_code == 404
        deleted = client.delete(f"/api/agent/conversations/{conversation_id}",
                                headers=_headers(account))
        assert deleted.status_code == 200
        assert deleted.json() == {"id": conversation_id, "deleted": True}
        assert client.get("/api/agent/conversations", headers=_headers(account)).json() == []

    db = database.connect(tenant_id)
    try:
        assert db.execute("SELECT count(*) AS n FROM agent_messages WHERE conversation_id=?",
                          (conversation_id,)).fetchone()["n"] == 0
        assert db.execute("SELECT count(*) AS n FROM agent_runs WHERE conversation_id=?",
                          (conversation_id,)).fetchone()["n"] == 0
        # 别人不归属该会话的运行记录不受影响。
        assert db.execute("SELECT count(*) AS n FROM agent_runs WHERE question='别人的任务'"
                          ).fetchone()["n"] == 1
    finally:
        db.close()


def test_agent_conversation_list_supports_offset_and_stable_order():
    from fastapi.testclient import TestClient

    from conftest import register_account
    from services.api.main import app

    account = register_account("Workbench Conversation Pages")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    expected_ids: list[str] = []
    try:
        kb_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO knowledge_bases(id,tenant_id,name,description,created_by) VALUES(?,?,'会话分页知识库','',?)",
            (kb_id, tenant_id, user_id),
        )
        for index in range(5):
            conversation_id = str(uuid.uuid4())
            expected_ids.append(conversation_id)
            db.execute(
                "INSERT INTO agent_conversations(id,tenant_id,user_id,knowledge_base_id,title,updated_at) "
                "VALUES(?,?,?,?,?, now() - make_interval(mins => ?))",
                (conversation_id, tenant_id, user_id, kb_id, f"会话 {index}", index),
            )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        first = client.get("/api/agent/conversations?limit=2", headers=_headers(account))
        assert first.status_code == 200
        assert [item["id"] for item in first.json()] == expected_ids[:2]

        second = client.get(
            "/api/agent/conversations?limit=2&offset=2", headers=_headers(account)
        )
        assert second.status_code == 200
        assert [item["id"] for item in second.json()] == expected_ids[2:4]

        last = client.get(
            "/api/agent/conversations?limit=2&offset=4", headers=_headers(account)
        )
        assert last.status_code == 200
        assert [item["id"] for item in last.json()] == expected_ids[4:]

        beyond = client.get(
            "/api/agent/conversations?limit=2&offset=5", headers=_headers(account)
        )
        assert beyond.status_code == 200
        assert beyond.json() == []
        assert client.get(
            "/api/agent/conversations?offset=-1", headers=_headers(account)
        ).status_code == 422


def test_agent_run_list_exposes_lineage_for_command_center_root_filter():
    from fastapi.testclient import TestClient

    from conftest import register_account, seed_agent, seed_child_run, seed_root_run
    from services.api.main import app

    account = register_account("Task Navigator Lineage")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id, "Lineage Worker")
        root_id = seed_root_run(db, tenant_id, user_id, agent_id)
        child_id = seed_child_run(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=agent_id,
            parent_run_id=root_id,
            root_run_id=root_id,
            step_id="lineage-1",
        )
    finally:
        db.close()

    with TestClient(app) as client:
        rows = client.get("/api/agent/runs?limit=10", headers=_headers(account))
        assert rows.status_code == 200
        by_id = {item["id"]: item for item in rows.json()}
        assert by_id[root_id]["parent_run_id"] is None
        assert by_id[root_id]["root_run_id"] == root_id
        assert by_id[child_id]["parent_run_id"] == root_id
        assert by_id[child_id]["root_run_id"] == root_id


def test_agent_run_search_is_scoped_to_roots_and_escapes_like_wildcards():
    from fastapi.testclient import TestClient

    from conftest import register_account, seed_agent, seed_child_run, seed_root_run
    from services.api.main import app

    account = register_account("Task Navigator Search")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id, "Search Worker")
        specialist_id = seed_agent(db, tenant_id, user_id, "Delegated Specialist")
        root_id = seed_root_run(db, tenant_id, user_id, agent_id)
        legacy_id = seed_root_run(db, tenant_id, user_id, agent_id)
        child_id = seed_child_run(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=agent_id,
            parent_run_id=root_id,
            root_run_id=root_id,
            step_id="search-1",
        )
        specialist_child_id = seed_child_run(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=specialist_id,
            parent_run_id=root_id,
            root_run_id=root_id,
            step_id="search-2",
        )
        db.execute("UPDATE agent_runs SET question=? WHERE id=?", ("修复闭环 旧任务", root_id))
        db.execute(
            "UPDATE agent_runs SET question=?, root_run_id=NULL WHERE id=?",
            ("修复闭环 旧格式", legacy_id),
        )
        db.execute("UPDATE agent_runs SET question=? WHERE id=?", ("修复闭环 子任务", child_id))
        db.execute(
            "UPDATE agent_runs SET question=? WHERE id=?",
            ("委派专属 子任务", specialist_child_id),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        headers = _headers(account)
        roots = client.get(
            "/api/agent/runs?q=修复闭环&roots_only=true&limit=10", headers=headers
        )
        assert roots.status_code == 200
        assert {item["id"] for item in roots.json()} == {root_id, legacy_id}

        mixed = client.get("/api/agent/runs?q=修复闭环&limit=10", headers=headers)
        assert {item["id"] for item in mixed.json()} == {root_id, legacy_id, child_id}

        # The root is a match when a delegated child ran as the searched Agent.
        delegated = client.get(
            "/api/agent/runs?q=Delegated%20Specialist&roots_only=true&limit=10", headers=headers
        )
        assert delegated.status_code == 200
        assert [item["id"] for item in delegated.json()] == [root_id]

        # Child questions and IDs are also searchable without surfacing the child as a root.
        for term in ("委派专属", specialist_child_id):
            matched = client.get(
                f"/api/agent/runs?q={term}&roots_only=true&limit=10", headers=headers
            )
            assert [item["id"] for item in matched.json()] == [root_id]
        assert {
            item["id"]
            for item in client.get(
                "/api/agent/runs?q=Delegated%20Specialist&limit=10", headers=headers
            ).json()
        } == {root_id, specialist_child_id}

        # q is a literal search term, not a raw LIKE pattern.
        assert client.get("/api/agent/runs?q=%25&limit=10", headers=headers).json() == []
        assert client.get("/api/agent/runs?q=_&limit=10", headers=headers).json() == []
        assert client.get("/api/agent/runs?q=_" + "x" * 121, headers=headers).status_code == 422


def test_agent_run_list_pages_past_the_first_hundred_roots_without_duplicates():
    from fastapi.testclient import TestClient

    from conftest import register_account, seed_agent, seed_root_run
    from services.api.main import app

    account = register_account("Task Navigator Paging")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    root_ids: list[str] = []
    try:
        agent_id = seed_agent(db, tenant_id, user_id, "Paging Worker")
        for index in range(105):
            root_id = seed_root_run(db, tenant_id, user_id, agent_id)
            db.execute(
                "UPDATE agent_runs SET question=?, created_at=now() - make_interval(mins => ?) "
                "WHERE id=?",
                (f"分页任务 {index}", index, root_id),
            )
            root_ids.append(root_id)
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        headers = _headers(account)
        first = client.get(
            "/api/agent/runs?roots_only=true&limit=100&offset=0", headers=headers
        )
        second = client.get(
            "/api/agent/runs?roots_only=true&limit=100&offset=100", headers=headers
        )
        assert first.status_code == 200
        assert second.status_code == 200
        first_ids = [item["id"] for item in first.json()]
        second_ids = [item["id"] for item in second.json()]
        assert len(first_ids) == 100
        assert len(second_ids) == 5
        assert set(first_ids).isdisjoint(second_ids)
        assert set(first_ids) | set(second_ids) == set(root_ids)
        assert first.json()[0]["question"] == "分页任务 0"
        assert second.json()[-1]["question"] == "分页任务 104"

        searched_first = client.get(
            "/api/agent/runs", params={"q": "分页任务", "roots_only": "true", "limit": 100},
            headers=headers,
        )
        searched_second = client.get(
            "/api/agent/runs",
            params={"q": "分页任务", "roots_only": "true", "limit": 100, "offset": 100},
            headers=headers,
        )
        assert len(searched_first.json()) == 100
        assert len(searched_second.json()) == 5
        assert set(item["id"] for item in searched_first.json()) | set(
            item["id"] for item in searched_second.json()
        ) == set(root_ids)

        assert client.get(
            "/api/agent/runs?roots_only=true&limit=100&offset=200", headers=headers
        ).json() == []
        assert client.get(
            "/api/agent/runs?roots_only=true&limit=100&offset=-1", headers=headers
        ).status_code == 422


def test_agent_run_search_ranks_exact_and_prefix_questions_before_newer_partial_matches():
    from fastapi.testclient import TestClient

    from conftest import register_account, seed_agent, seed_root_run
    from services.api.main import app

    account = register_account("Task Navigator Relevance")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        agent_id = seed_agent(db, tenant_id, user_id, "Relevance Worker")

        def seed(question: str, minutes_ago: int) -> str:
            root_id = seed_root_run(db, tenant_id, user_id, agent_id)
            db.execute(
                "UPDATE agent_runs SET question=?, created_at=now() - make_interval(mins => ?) "
                "WHERE id=?",
                (question, minutes_ago, root_id),
            )
            return root_id

        exact_id = seed("验收报告", 5)
        prefix_newer_id = seed("验收报告：最终版", 2)
        prefix_older_id = seed("验收报告：历史版", 4)
        partial_newer_id = seed("请查看验收报告并确认", 1)
        partial_older_id = seed("请跟进验收报告", 3)
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        response = client.get(
            "/api/agent/runs?q=验收报告&roots_only=true&limit=20", headers=_headers(account)
        )
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [
            exact_id,
            prefix_newer_id,
            prefix_older_id,
            partial_newer_id,
            partial_older_id,
        ]


def test_agent_run_search_ranks_exact_agent_name_ahead_of_newer_question_mention():
    from fastapi.testclient import TestClient

    from conftest import register_account, seed_agent, seed_root_run
    from services.api.main import app

    account = register_account("Task Navigator Agent Relevance")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        exact_agent_id = seed_agent(db, tenant_id, user_id, "验收 Agent")
        other_agent_id = seed_agent(db, tenant_id, user_id, "Other Worker")
        exact_id = seed_root_run(db, tenant_id, user_id, exact_agent_id)
        mention_id = seed_root_run(db, tenant_id, user_id, other_agent_id)
        db.execute(
            "UPDATE agent_runs SET created_at=now() - make_interval(mins => 5) WHERE id=?",
            (exact_id,),
        )
        db.execute(
            "UPDATE agent_runs SET question=?, created_at=now() - make_interval(mins => 1) "
            "WHERE id=?",
            ("请确认验收 Agent 的回复", mention_id),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        response = client.get(
            "/api/agent/runs", params={"q": "验收 Agent", "roots_only": "true", "limit": 20},
            headers=_headers(account),
        )
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [exact_id, mention_id]


def test_agent_run_search_ranks_direct_matches_ahead_of_delegated_child_matches():
    from fastapi.testclient import TestClient

    from conftest import register_account, seed_agent, seed_child_run, seed_root_run
    from services.api.main import app

    account = register_account("Task Navigator Child Relevance")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    try:
        direct_agent_id = seed_agent(db, tenant_id, user_id, "Direct Worker")
        delegated_agent_id = seed_agent(db, tenant_id, user_id, "Delegated Worker")
        direct_id = seed_root_run(db, tenant_id, user_id, direct_agent_id)
        delegated_root_id = seed_root_run(db, tenant_id, user_id, delegated_agent_id)
        child_id = seed_child_run(
            db,
            tenant_id=tenant_id,
            user_id=user_id,
            agent_id=delegated_agent_id,
            parent_run_id=delegated_root_id,
            root_run_id=delegated_root_id,
            step_id="relevance-child",
        )
        db.execute(
            "UPDATE agent_runs SET question=?, created_at=now() - make_interval(mins => 5) "
            "WHERE id=?",
            ("直接命中 的根问题", direct_id),
        )
        db.execute(
            "UPDATE agent_runs SET question=?, created_at=now() - make_interval(mins => 1) "
            "WHERE id=?",
            ("普通根任务", delegated_root_id),
        )
        db.execute(
            "UPDATE agent_runs SET question=? WHERE id=?",
            ("直接命中 的子问题", child_id),
        )
        db.commit()
    finally:
        db.close()

    with TestClient(app) as client:
        response = client.get(
            "/api/agent/runs?q=直接命中&roots_only=true&limit=20", headers=_headers(account)
        )
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [direct_id, delegated_root_id]
