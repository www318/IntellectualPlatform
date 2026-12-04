"""IPX Context Engine Phase 3：实体消歧、关系投影与图谱查询。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.api import database, entity_resolution


@pytest.fixture()
def tenant():
    from conftest import register_account

    account = register_account("Entity Resolution Tenant")
    tenant_id = account["user"]["tenant_id"]
    user_id = account["user"]["id"]
    db = database.connect(tenant_id)
    kb_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO knowledge_bases(id,tenant_id,name,created_by) VALUES(?,?,'KB',?)",
        (kb_id, tenant_id, user_id),
    )
    db.commit()
    yield account, db, kb_id
    db.close()


def _document(db, tenant_id: str, kb_id: str, user_id: str, content: str, filename: str) -> str:
    document_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,content,byte_size,"
        "version,status,checksum,created_by) "
        "VALUES(?,?,?,?,'text/markdown',?,?,1,'indexed',?,?)",
        (document_id, tenant_id, kb_id, filename, content, len(content.encode()), uuid.uuid4().hex, user_id),
    )
    db.commit()
    return document_id


def test_normalize_name_folds_width_spacing_and_case():
    assert entity_resolution.normalize_name("ＩＰＸ　Ｐｒｏｊｅｃｔ") == "ipxproject"
    assert entity_resolution.normalize_name("IPX-项目") == "ipx项目"
    assert entity_resolution.normalize_name(" 张 三 ") == "张三"


def test_resolve_entity_id_prefers_alias_and_normalized_match(tenant):
    from services.api.context_facts import add_alias, extract_and_store

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    extract_and_store(db, tenant_id, document_id, content)

    canonical = entity_resolution.resolve_entity_id(db, tenant_id, "IPX 项目")
    assert canonical
    add_alias(db, tenant_id, canonical, "IPX")
    assert entity_resolution.resolve_entity_id(db, tenant_id, "IPX") == canonical
    # 规范化等值：全半角/空白差异不再新建实体
    assert entity_resolution.resolve_entity_id(db, tenant_id, "ＩＰＸ　项目") == canonical
    assert entity_resolution.resolve_entity_id(db, tenant_id, "不存在的东西") is None


def test_fact_extraction_projects_entity_relations(tenant):
    from services.api.context_facts import extract_and_store

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    content = "张三负责 IPX 项目，自 2025 年 1 月起。"
    document_id = _document(db, tenant_id, kb_id, user_id, content, "a.md")
    extract_and_store(db, tenant_id, document_id, content)

    rows = db.execute(
        "SELECT relation, s.name AS source_name, t.name AS target_name FROM entity_relations r "
        "JOIN entities s ON s.id=r.source_entity_id JOIN entities t ON t.id=r.target_entity_id "
        "WHERE r.tenant_id=?",
        (tenant_id,),
    ).fetchall()
    assert len(rows) == 1
    assert str(rows[0]["relation"]) == "RESPONSIBLE_FOR"
    assert (str(rows[0]["source_name"]), str(rows[0]["target_name"])) == ("张三", "IPX 项目")


def test_multi_hop_and_related_names(tenant):
    from services.api.context_facts import extract_and_store

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    # 张三负责 IPX 项目；李四负责 张三（两跳链：李四 → 张三 → IPX 项目）
    for content, filename in (
        ("张三负责 IPX 项目，自 2025 年 1 月起。", "a.md"),
        ("李四负责 张三，自 2025 年 1 月起。", "b.md"),
    ):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)

    zhang = entity_resolution.resolve_entity_id(db, tenant_id, "张三")
    neighbors = entity_resolution.multi_hop_neighbors(db, tenant_id, zhang, hops=2, limit=10)
    names = {item["name"] for item in neighbors}
    assert {"IPX 项目", "李四"} <= names
    assert all(item["depth"] <= 2 for item in neighbors)

    related = entity_resolution.related_entity_names(db, tenant_id, ["张三"], hops=1, limit=8)
    assert "IPX 项目" in related and "李四" in related
    assert "张三" not in related


def test_discover_alias_pairs_finds_containment_and_skips_registered(tenant):
    from services.api.context_facts import add_alias, extract_and_store

    account, db, kb_id = tenant
    tenant_id, user_id = account["user"]["tenant_id"], account["user"]["id"]
    for content, filename in (
        ("张三负责 IPX 项目，自 2025 年 1 月起。", "a.md"),
        ("李四负责 IPX，自 2025 年 1 月起。", "b.md"),
    ):
        document_id = _document(db, tenant_id, kb_id, user_id, content, filename)
        extract_and_store(db, tenant_id, document_id, content)

    pairs = entity_resolution.discover_alias_pairs(db, tenant_id)
    # "IPX" 是 "IPX 项目" 的规范化子串 → 建议别名
    assert any(pair["alias"] == "IPX" and pair["entity_name"] == "IPX 项目" for pair in pairs)

    canonical = entity_resolution.resolve_entity_id(db, tenant_id, "IPX 项目")
    add_alias(db, tenant_id, canonical, "IPX")
    pairs_after = entity_resolution.discover_alias_pairs(db, tenant_id)
    assert not any(pair["alias"] == "IPX" for pair in pairs_after)
