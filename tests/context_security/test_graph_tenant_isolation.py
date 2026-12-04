"""Batch 2：实体图谱的跨租户隔离（entities / entity_aliases / entity_relations）。

攻击面：同名实体跨租户互相污染解析结果；跨租户关系边把 B 的实体拉进 A 的
多跳邻居；A 的治理操作改到 B 的实体/别名。
"""
from __future__ import annotations

import uuid

from testlib import register_account
from services.api import database
from services.api.context_facts import add_alias
from services.api.entity_resolution import (
    multi_hop_neighbors,
    related_entity_names,
    resolve_entity_id,
)


def _seed_tenants():
    accounts = {}
    for tag in ("A", "B"):
        account = register_account(f"GraphIso Tenant {tag}")
        tenant_id = account["user"]["tenant_id"]
        db = database.connect(tenant_id)
        accounts[tag] = {"tenant_id": tenant_id, "user_id": account["user"]["id"], "db": db}
    return accounts


def _entity(db, tenant_id: str, name: str) -> str:
    entity_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO entities(id,tenant_id,name,entity_type) VALUES(?,?,?,'term')",
        (entity_id, tenant_id, name),
    )
    db.commit()
    return entity_id


def _relation(db, tenant_id: str, source: str, target: str, relation: str) -> None:
    db.execute(
        "INSERT INTO entity_relations(tenant_id,source_entity_id,target_entity_id,relation,weight) "
        "VALUES(?,?,?,?,1.0)",
        (tenant_id, source, target, relation),
    )
    db.commit()


def test_same_name_resolves_to_own_tenant_entity():
    accounts = _seed_tenants()
    try:
        ids = {}
        for tag in ("A", "B"):
            ids[tag] = _entity(accounts[tag]["db"], accounts[tag]["tenant_id"], "张三")
        assert ids["A"] != ids["B"]

        for tag in ("A", "B"):
            entry = accounts[tag]
            resolved = resolve_entity_id(entry["db"], entry["tenant_id"], "张三")
            assert resolved == ids[tag]
    finally:
        for entry in accounts.values():
            entry["db"].close()


def test_alias_operations_cannot_cross_tenants():
    accounts = _seed_tenants()
    try:
        entity_b = _entity(accounts["B"]["db"], accounts["B"]["tenant_id"], "IPX平台")
        # A 的治理面拿 B 的 entity_id 加别名 → LookupError。
        try:
            add_alias(accounts["A"]["db"], accounts["A"]["tenant_id"], entity_b, "IPX")
            raised = False
        except LookupError:
            raised = True
        assert raised

        row = accounts["B"]["db"].execute(
            "SELECT alias FROM entity_aliases WHERE tenant_id=?",
            (accounts["B"]["tenant_id"],),
        ).fetchall()
        assert row == []
    finally:
        for entry in accounts.values():
            entry["db"].close()


def test_multi_hop_never_traverses_cross_tenant_edges():
    """跨租户边在 V116 之后由复合外键直接拒绝；多跳仍只在租户内扩展。"""
    accounts = _seed_tenants()
    try:
        entry_a, entry_b = accounts["A"], accounts["B"]
        a_root = _entity(entry_a["db"], entry_a["tenant_id"], "甲")
        a_leaf = _entity(entry_a["db"], entry_a["tenant_id"], "乙")
        b_leaf = _entity(entry_b["db"], entry_b["tenant_id"], "丙")
        _relation(entry_a["db"], entry_a["tenant_id"], a_root, a_leaf, "works_with")

        # 污染边：挂在 A 租户下、但指向 B 的实体 id。FK (tenant_id, id) 拒绝写入，
        # 不再依赖查询期过滤才避免跨租户可见。
        from services.api.database import is_integrity_error

        try:
            _relation(entry_a["db"], entry_a["tenant_id"], a_root, b_leaf, "works_with")
            rejected = False
        except Exception as error:  # noqa: BLE001 - 断言具体是完整性错误
            entry_a["db"].rollback()
            rejected = is_integrity_error(error)
        assert rejected

        neighbors = multi_hop_neighbors(entry_a["db"], entry_a["tenant_id"], a_root, hops=2)
        neighbor_ids = {str(item["entity_id"]) for item in neighbors}
        assert a_leaf in neighbor_ids
        assert b_leaf not in neighbor_ids

        names = related_entity_names(entry_a["db"], entry_a["tenant_id"], ["甲"], hops=2)
        assert "乙" in names
        assert "丙" not in names

        # 反向：B 的图同样看不到 A 的实体。
        b_root = _entity(entry_b["db"], entry_b["tenant_id"], "丁")
        b_names = related_entity_names(entry_b["db"], entry_b["tenant_id"], ["丁"], hops=2)
        assert "甲" not in b_names and "乙" not in b_names
    finally:
        for entry in accounts.values():
            entry["db"].close()
