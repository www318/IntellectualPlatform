"""KG-13-04 Temporal Unification：统一时间语义、历史、版本比较与 ACL。

时间线（现实 vs 系统认知）：
    Team A 负责 IPX：valid [2026-01-01, 2026-03-01)  tx [2026-01-02, 2026-03-10)
    Team B 负责 IPX：valid [2026-03-01, ∞)           tx [2026-03-10, ∞)
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from conftest import issue_token, register_account
from services.api import database
from services.api.document_acl import replace_document_acl
from services.api.main import app
from services.knowledge_graph.memory_integration.errors import (
    EntityUnavailableError,
    ProvenanceAccessDeniedError,
)
from services.knowledge_graph.memory_integration.temporal import TemporalQueryService

service = TemporalQueryService()

JAN_01 = datetime(2026, 1, 1, tzinfo=UTC)
JAN_02 = datetime(2026, 1, 2, tzinfo=UTC)
FEB_01 = datetime(2026, 2, 1, tzinfo=UTC)
FEB_05 = datetime(2026, 2, 5, tzinfo=UTC)
FEB_15 = datetime(2026, 2, 15, tzinfo=UTC)
MAR_01 = datetime(2026, 3, 1, tzinfo=UTC)
MAR_05 = datetime(2026, 3, 5, tzinfo=UTC)
MAR_10 = datetime(2026, 3, 10, tzinfo=UTC)
APR_01 = datetime(2026, 4, 1, tzinfo=UTC)


@pytest.fixture()
def graph():
    from packages.connector_hub.models import AclEntry

    account = register_account("KG13 Temporal")
    tenant_id = account["user"]["tenant_id"]
    owner = account["user"]["id"]
    member = str(uuid.uuid4())
    other = str(uuid.uuid4())
    db = database.connect(tenant_id)
    for user_id, label in ((member, "Member"), (other, "Other")):
        db.execute(
            "INSERT INTO users(id,tenant_id,email,display_name,password_hash) "
            "VALUES(?,?,?,?,'h')",
            (user_id, tenant_id, f"{label.lower()}-{user_id[:8]}@example.test", label),
        )
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, owner),
    )
    db.commit()

    def document(filename: str, content: str) -> str:
        document_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,"
            "version,status,content,checksum,created_by,chunk_count) "
            "VALUES(?,?,?,?,'text/markdown',?,'1','indexed',?,'',?,1)",
            (document_id, tenant_id, kb_id, filename, f"key-{document_id}", content, owner),
        )
        return document_id

    def entity(name: str) -> str:
        entity_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
            (entity_id, tenant_id, name),
        )
        return entity_id

    def fact(subject: str, predicate: str, object_id: str, document_id: str, *,
             valid_from, valid_to, tx_from, tx_to, status: str) -> str:
        fact_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO facts(id,tenant_id,subject_entity_id,predicate,object_entity_id,"
            "object_literal,valid_from,valid_to,tx_from,tx_to,status,confidence,extractor) "
            "VALUES(?,?,?,?,?,'',?,?,?,?,?,0.9,'rules-v1')",
            (
                fact_id, tenant_id, subject, predicate, object_id,
                valid_from, valid_to, tx_from, tx_to, status,
            ),
        )
        db.execute(
            "INSERT INTO fact_evidence(tenant_id,fact_id,document_id,quote) VALUES(?,?,?,?)",
            (tenant_id, fact_id, document_id, "摘录"),
        )
        return fact_id

    def memory(user_id: str, content: str, *, valid_from, tx_from, tx_to, status: str,
               superseded_by=None) -> str:
        memory_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO agent_memories(id,tenant_id,user_id,kind,content,content_hash,"
            "confidence,source,status,valid_from,tx_from,tx_to,superseded_by) "
            "VALUES(?,?,?,'project',?,?,0.8,'explicit',?,?,?,?,?)",
            (
                memory_id, tenant_id, user_id, content,
                hashlib.sha256(content.encode()).hexdigest(),
                status, valid_from, tx_from, tx_to, superseded_by,
            ),
        )
        return memory_id

    public = document("public.md", "IPX 项目负责人变更记录。")
    secret = document("secret.md", "黑匣项目负责人。")

    ipx = entity("IPX 项目")
    team_a = entity("Team A")
    team_b = entity("Team B")
    team_c = entity("Team C")
    for node in (ipx, team_a, team_b, team_c):
        db.execute(
            "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0)",
            (tenant_id, public, node),
        )

    fact_a = fact(team_a, "RESPONSIBLE_FOR", ipx, public,
                  valid_from=JAN_01, valid_to=MAR_01, tx_from=JAN_02, tx_to=MAR_10,
                  status="superseded")
    fact_b = fact(team_b, "RESPONSIBLE_FOR", ipx, public,
                  valid_from=MAR_01, valid_to=None, tx_from=MAR_10, tx_to=None,
                  status="active")
    fact_retracted = fact(team_c, "RESPONSIBLE_FOR", ipx, public,
                          valid_from=FEB_01, valid_to=None, tx_from=FEB_01, tx_to=FEB_05,
                          status="retracted")

    # 关系投影：只维护 status/version，没有历史窗口。
    relation_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,relation,"
        "document_id,weight,confidence,status) VALUES(?,?,?,?,'RESPONSIBLE_FOR',?,1.0,0.9,'ACTIVE')",
        (relation_id, tenant_id, team_b, ipx, public),
    )
    db.execute(
        "INSERT INTO entity_relation_evidence(tenant_id,relation_id,document_id,excerpt) "
        "VALUES(?,?,?,'Team B 负责 IPX')",
        (tenant_id, relation_id, public),
    )
    hidden_relation = str(uuid.uuid4())
    hidden_entity = entity("黑匣项目")
    db.execute(
        "INSERT INTO entity_relations(id,tenant_id,source_entity_id,target_entity_id,relation,"
        "document_id,weight,confidence,status) VALUES(?,?,?,?,'RESPONSIBLE_FOR',?,1.0,0.9,'ACTIVE')",
        (hidden_relation, tenant_id, team_c, hidden_entity, secret),
    )
    db.execute(
        "INSERT INTO entity_relation_evidence(tenant_id,relation_id,document_id,excerpt) "
        "VALUES(?,?,?,'机密')",
        (tenant_id, hidden_relation, secret),
    )
    replace_document_acl(db, tenant_id, secret, [AclEntry("user", other)])

    memory_v2 = memory(owner, "IPX 负责人是 Team B", valid_from=MAR_10, tx_from=MAR_10,
                       tx_to=None, status="active")
    memory_v1 = memory(owner, "IPX 负责人是 Team A", valid_from=JAN_02, tx_from=JAN_02,
                       tx_to=MAR_10, status="superseded", superseded_by=memory_v2)
    member_memory = memory(member, "我负责 IPX 的后端", valid_from=MAR_10, tx_from=MAR_10,
                           tx_to=None, status="active")
    db.execute(
        "INSERT INTO memory_entity_links(id,tenant_id,memory_id,entity_id,link_type,confidence,"
        "status,match_basis,matched_value) VALUES(?,?,?,?,'MANUAL',1.0,'CONFIRMED','manual','IPX 项目')",
        (str(uuid.uuid4()), tenant_id, memory_v2, ipx),
    )
    db.execute(
        "INSERT INTO memory_entity_links(id,tenant_id,memory_id,entity_id,link_type,confidence,"
        "status,match_basis,matched_value) VALUES(?,?,?,?,'MANUAL',1.0,'PENDING','manual','IPX 项目')",
        (str(uuid.uuid4()), tenant_id, memory_v1, ipx),
    )
    db.commit()
    yield {
        "db": db, "tenant_id": tenant_id, "owner": owner, "member": member, "other": other,
        "entities": {"ipx": ipx, "team_a": team_a, "team_b": team_b, "hidden": hidden_entity},
        "relations": {"public": relation_id, "hidden": hidden_relation},
        "facts": {"a": fact_a, "b": fact_b, "retracted": fact_retracted},
        "memories": {"v1": memory_v1, "v2": memory_v2, "member": member_memory},
        "headers": {"Authorization": f"Bearer {account['access_token']}"},
        "member_headers": {"Authorization": f"Bearer {issue_token(member, tenant_id)}"},
    }
    db.close()


def _facts(result: dict) -> list[dict]:
    return [item for item in result["items"] if item["kind"] == "fact"]


def test_query_current_and_past_facts(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    ipx = graph["entities"]["ipx"]

    current = service.query_knowledge_at(
        db, tenant_id, valid_at=APR_01, known_at=APR_01, entity_id=ipx,
        user_id=graph["owner"],
    )
    assert [item["id"] for item in _facts(current)] == [graph["facts"]["b"]]
    assert current["semantics"] == "[from, to)"

    # 3 月 5 日系统当时的认知：2 月 15 日的负责人是 Team A。
    believed = service.query_knowledge_at(
        db, tenant_id, valid_at=FEB_15, known_at=MAR_05, entity_id=ipx,
        user_id=graph["owner"],
    )
    assert [item["id"] for item in _facts(believed)] == [graph["facts"]["a"]]

    # 3 月 5 日的真实负责人（以当前认知回看）是 Team B。
    reality = service.query_knowledge_at(
        db, tenant_id, valid_at=MAR_05, known_at=APR_01, entity_id=ipx,
        user_id=graph["owner"],
    )
    assert [item["id"] for item in _facts(reality)] == [graph["facts"]["b"]]


def test_superseded_and_retracted_handling(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    ipx = graph["entities"]["ipx"]

    history = service.get_entity_history(db, tenant_id, ipx, user_id=graph["owner"])
    by_id = {item["id"]: item for item in history["facts"]}
    assert by_id[graph["facts"]["a"]]["status"] == "superseded"
    assert by_id[graph["facts"]["a"]]["effective"] is True
    assert by_id[graph["facts"]["retracted"]]["effective"] is False

    result = service.query_knowledge_at(
        db, tenant_id, valid_at=FEB_15, known_at=FEB_15, entity_id=ipx,
        user_id=graph["owner"],
    )
    assert all(item["id"] != graph["facts"]["retracted"] for item in _facts(result))


def test_interval_boundary_has_no_duplicate_versions(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    ipx = graph["entities"]["ipx"]

    # valid_to 与新事实 valid_from 相等：左闭右开，只保留新版本。
    boundary = service.query_knowledge_at(
        db, tenant_id, valid_at=MAR_01, known_at=APR_01, entity_id=ipx,
        user_id=graph["owner"],
    )
    assert [item["id"] for item in _facts(boundary)] == [graph["facts"]["b"]]

    # tx_to 与新版本 tx_from 相等：同一时刻只相信新版本。
    tx_boundary = service.query_knowledge_at(
        db, tenant_id, valid_at=APR_01, known_at=MAR_10, entity_id=ipx,
        user_id=graph["owner"],
    )
    assert [item["id"] for item in _facts(tx_boundary)] == [graph["facts"]["b"]]


def test_memory_and_graph_share_time_semantics(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    ipx = graph["entities"]["ipx"]

    before = service.query_knowledge_at(
        db, tenant_id, valid_at=FEB_15, known_at=MAR_05, entity_id=ipx,
        user_id=graph["owner"],
    )
    memories_before = [item for item in before["items"] if item["kind"] == "memory"]
    assert [item["id"] for item in memories_before] == [graph["memories"]["v1"]]

    after = service.query_knowledge_at(
        db, tenant_id, valid_at=APR_01, known_at=APR_01, entity_id=ipx,
        user_id=graph["owner"],
    )
    memories_after = [item for item in after["items"] if item["kind"] == "memory"]
    assert [item["id"] for item in memories_after] == [graph["memories"]["v2"]]
    assert after["history_complete"] == {"facts": True, "memories": True, "relations": False}


def test_private_memory_history_is_owner_only(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]

    history = service.get_memory_history(
        db, tenant_id, graph["memories"]["v1"], user_id=graph["owner"],
    )
    assert history["total"] == 2
    assert [item["is_current"] for item in history["items"]] == [False, True]

    with pytest.raises(ProvenanceAccessDeniedError):
        service.get_memory_history(
            db, tenant_id, graph["memories"]["v1"], user_id=graph["member"],
        )


def test_cross_tenant_and_acl_boundaries(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]

    other_tenant = str(uuid.uuid4())
    root = database.connect()
    root.execute("INSERT INTO tenants(id,name,slug) VALUES(?, 'Other', ?)", (other_tenant, other_tenant))
    root.commit()
    other_db = database.connect(other_tenant)
    foreign_entity = str(uuid.uuid4())
    try:
        other_db.execute(
            "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
            (foreign_entity, other_tenant, "外部实体"),
        )
        other_db.commit()
        with pytest.raises(EntityUnavailableError):
            service.query_knowledge_at(
                db, tenant_id, valid_at=APR_01, known_at=APR_01,
                entity_id=foreign_entity, user_id=graph["owner"],
            )
    finally:
        other_db.close()
        root.close()

    # 关系投影受 graph_acl 约束：成员能看到公开关系，看不到机密文档支撑的关系。
    member_view = service.get_entity_history(
        db, tenant_id, graph["entities"]["ipx"], user_id=graph["member"],
    )
    assert [item["id"] for item in member_view["relations"]] == [graph["relations"]["public"]]
    with pytest.raises(EntityUnavailableError):
        service.get_entity_history(
            db, tenant_id, graph["entities"]["hidden"], user_id=graph["member"],
        )
    owner_view = service.get_entity_history(
        db, tenant_id, graph["entities"]["ipx"], user_id=graph["owner"],
    )
    assert owner_view["relations"][0]["history_complete"] is False
    assert [item["id"] for item in owner_view["memories"]] == [graph["memories"]["v2"]]
    assert owner_view["memories"][0]["access_scope"] == "owner"


def test_compare_knowledge_versions(graph):
    db, tenant_id = graph["db"], graph["tenant_id"]
    diff = service.compare_knowledge_versions(
        db, tenant_id, graph["entities"]["ipx"], FEB_15, APR_01, user_id=graph["owner"],
    )
    assert [item["id"] for item in diff["removed"]] == [graph["facts"]["a"]]
    assert [item["id"] for item in diff["added"]] == [graph["facts"]["b"]]
    assert diff["known_at_end"] == APR_01.isoformat()


def test_temporal_api_endpoints(graph):
    owner_headers, member_headers = graph["headers"], graph["member_headers"]
    ipx = graph["entities"]["ipx"]
    with TestClient(app) as client:
        query = client.get(
            f"/api/knowledge-graph/temporal/query?valid_at=2026-03-05T00:00:00Z"
            f"&known_at=2026-03-05T00:00:00Z&entity_id={ipx}",
            headers=owner_headers,
        )
        assert query.status_code == 200, query.text
        assert query.json()["semantics"] == "[from, to)"

        assert client.get(
            f"/api/memories/{graph['memories']['v1']}/history", headers=member_headers,
        ).status_code == 403
        assert client.get(
            f"/api/memories/{graph['memories']['v1']}/history", headers=owner_headers,
        ).status_code == 200

        assert client.get(
            f"/api/knowledge-graph/entities/{ipx}/history", headers=member_headers,
        ).status_code == 200
        assert client.get(
            f"/api/knowledge-graph/entities/{ipx}/temporal-diff"
            "?start_time=2026-02-15T00:00:00Z&end_time=2026-04-01T00:00:00Z",
            headers=owner_headers,
        ).status_code == 200
        assert client.get(
            f"/api/knowledge-graph/temporal/query?entity_id={uuid.uuid4()}",
            headers=owner_headers,
        ).status_code == 404
