"""A2A Trust Center：组织信任、Agent 信任、Skill 授权与数据共享策略。

信任是三级而不是一级：信任组织不等于信任它的每个 Agent，信任某个 Agent 也不
等于允许它执行所有 Skill。因此一条策略只覆盖「一个组织 + 至多一个 Agent」，
Agent 级策略优先于组织级策略；两者都不存在即拒绝。

默认拒绝贯穿全流程：策略创建后是 ``pending``，必须显式批准；撤销立即生效；
远端 Card 发生实质性变更后，Agent 级策略回到 ``pending``，重新审核之前不产生
任何授权。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

#: 数据分级。跨组织发送默认只允许 public；internal 与 restricted 必须显式开启。
DATA_CLASSIFICATIONS = ("public", "internal", "restricted")

DEFAULT_DATA_SHARING = {"public": True, "internal": False, "restricted": False}


class TrustError(ValueError):
    """信任策略操作不合法。"""


@dataclass(frozen=True)
class Decision:
    """一次授权判断的结果。``reason`` 会写进审计，可以直接给管理员看。"""

    allowed: bool
    reason: str
    policy_id: str | None = None


def create_policy(
    db,
    *,
    tenant_id: str,
    organization_id: str,
    agent_id: str | None = None,
    allowed_skills: list[str] | None = None,
    data_sharing: dict[str, bool] | None = None,
    limits: dict[str, Any] | None = None,
    allow_files: bool = False,
    allow_async: bool = True,
    allow_push: bool = False,
    created_by: str | None = None,
) -> dict[str, Any]:
    """新建一条待审核的信任策略。

    新策略一律 ``pending``：创建与批准必须是两个动作，否则「谁建谁生效」会让
    审批形同虚设。
    """
    sharing = {**DEFAULT_DATA_SHARING, **(data_sharing or {})}
    unknown = set(sharing) - set(DATA_CLASSIFICATIONS)
    if unknown:
        raise TrustError(f"未知的数据级别：{', '.join(sorted(unknown))}")
    if agent_id is not None:
        _require_agent_in_organization(db, tenant_id, agent_id, organization_id)
    policy_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO a2a_trust_policies(id,tenant_id,organization_id,agent_id,status,allowed_skills,"
        "data_sharing,limits,allow_files,allow_async,allow_push,created_by) "
        "VALUES(?,?,?,?,'pending',?,?,?,?,?,?,?)",
        (
            policy_id, tenant_id, organization_id, agent_id, allowed_skills or [], sharing,
            limits or {}, allow_files, allow_async, allow_push, created_by,
        ),
    )
    db.commit()
    return get_policy(db, tenant_id, policy_id)


def get_policy(db, tenant_id: str, policy_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM a2a_trust_policies WHERE tenant_id=? AND id=?", (tenant_id, policy_id)
    ).fetchone()
    return _policy(dict(row)) if row else None


def list_policies(db, tenant_id: str, organization_id: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM a2a_trust_policies WHERE tenant_id=?"
    params: list[Any] = [tenant_id]
    if organization_id:
        sql += " AND organization_id=?"
        params.append(organization_id)
    sql += " ORDER BY created_at DESC"
    return [_policy(dict(row)) for row in db.execute(sql, params).fetchall()]


def approve_policy(db, *, tenant_id: str, policy_id: str, approved_by: str) -> dict[str, Any]:
    """批准策略并固化当前的 Card 指纹。

    指纹是「批准时看到的能力」：之后远端改了技能或安全声明，指纹对不上，
    策略自动回到待审核。
    """
    policy = get_policy(db, tenant_id, policy_id)
    if policy is None:
        raise TrustError("信任策略不存在")
    if policy["status"] == "revoked":
        raise TrustError("已撤销的策略不能重新批准")
    fingerprint = ""
    if policy["agent_id"]:
        _require_agent_in_organization(db, tenant_id, policy["agent_id"], policy["organization_id"])
        fingerprint = _agent_fingerprint(db, tenant_id, policy["agent_id"])
    db.execute(
        "UPDATE a2a_trust_policies SET status='active', approved_by=?, approved_at=now(), "
        "card_fingerprint=?, review_reason='', updated_at=now() WHERE tenant_id=? AND id=?",
        (approved_by, fingerprint, tenant_id, policy_id),
    )
    db.commit()
    return get_policy(db, tenant_id, policy_id)


def suspend_policy(db, *, tenant_id: str, policy_id: str) -> dict[str, Any]:
    return _set_status(db, tenant_id, policy_id, "suspended")


def revoke_policy(db, *, tenant_id: str, policy_id: str) -> dict[str, Any]:
    """撤销信任。撤销不可逆：需要重新合作只能新建策略并重新审批。"""
    db.execute(
        "UPDATE a2a_trust_policies SET status='revoked', revoked_at=now(), updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (tenant_id, policy_id),
    )
    db.commit()
    policy = get_policy(db, tenant_id, policy_id)
    if policy is None:
        raise TrustError("信任策略不存在")
    return policy


def evaluate(
    db,
    *,
    tenant_id: str,
    organization_id: str,
    agent_id: str,
    skill_id: str,
    data_classification: str = "public",
) -> Decision:
    """判断一次跨组织调用是否被授权。

    这是 A2A Server 与 Client 共同依赖的唯一判断入口：不要在别处再写一份
    「看起来差不多」的授权逻辑，那正是越权通道的来源。
    """
    agent = db.execute(
        "SELECT id, organization_id FROM a2a_agents WHERE tenant_id=? AND id=?",
        (tenant_id, agent_id),
    ).fetchone()
    if agent is None:
        return Decision(False, "Agent 未登记")
    if agent["organization_id"] != organization_id:
        return Decision(False, "Agent 不属于该组织")

    row = db.execute(
        "SELECT * FROM a2a_trust_policies WHERE tenant_id=? AND organization_id=? AND agent_id=?",
        (tenant_id, organization_id, agent_id),
    ).fetchone()
    if row is None:
        row = db.execute(
            "SELECT * FROM a2a_trust_policies WHERE tenant_id=? AND organization_id=? AND agent_id IS NULL",
            (tenant_id, organization_id),
        ).fetchone()
    if row is None:
        return Decision(False, "未建立信任关系")

    policy = _policy(dict(row))
    if policy["status"] != "active":
        reason = policy["review_reason"] or ""
        return Decision(False, f"信任策略状态为 {policy['status']}{'：' + reason if reason else ''}",
                        policy["id"])

    if not skill_id:
        return Decision(False, "未指定要执行的 Skill", policy["id"])
    if not policy["allowed_skills"]:
        return Decision(False, "策略未授权任何 Skill", policy["id"])
    if skill_id not in policy["allowed_skills"]:
        return Decision(False, f"Skill 未获授权：{skill_id}", policy["id"])

    if data_classification not in DATA_CLASSIFICATIONS:
        return Decision(False, f"未知的数据级别：{data_classification}", policy["id"])
    if not policy["data_sharing"].get(data_classification, False):
        return Decision(False, f"数据级别 {data_classification} 未获授权共享", policy["id"])

    return Decision(True, "已授权", policy["id"])


def review_after_card_change(
    db, *, tenant_id: str, agent_id: str, fingerprint: str, changes: list[str]
) -> int:
    """Card 发生实质性变更后，把相关 Agent 级策略打回待审核。

    只处理指纹不一致的策略：描述文案这类不影响授权的改动不会打断已有信任。
    返回被打回的策略数量，供调用方写入审计。
    """
    if not changes:
        return 0
    reason = "Agent Card 发生实质性变更：" + "、".join(changes)
    cursor = db.execute(
        "UPDATE a2a_trust_policies SET status='pending', review_reason=?, updated_at=now() "
        "WHERE tenant_id=? AND agent_id=? AND status='active' AND card_fingerprint <> ?",
        (reason, tenant_id, agent_id, fingerprint),
    )
    db.commit()
    return cursor.rowcount or 0


def _set_status(db, tenant_id: str, policy_id: str, status: str) -> dict[str, Any]:
    db.execute(
        "UPDATE a2a_trust_policies SET status=?, updated_at=now() WHERE tenant_id=? AND id=?",
        (status, tenant_id, policy_id),
    )
    db.commit()
    policy = get_policy(db, tenant_id, policy_id)
    if policy is None:
        raise TrustError("信任策略不存在")
    return policy


def _require_agent_in_organization(db, tenant_id: str, agent_id: str, organization_id: str) -> None:
    row = db.execute(
        "SELECT organization_id FROM a2a_agents WHERE tenant_id=? AND id=?", (tenant_id, agent_id)
    ).fetchone()
    if row is None:
        raise TrustError("Agent 未登记")
    if row["organization_id"] != organization_id:
        raise TrustError("Agent 不属于该组织")


def _agent_fingerprint(db, tenant_id: str, agent_id: str) -> str:
    row = db.execute(
        "SELECT material_fingerprint FROM a2a_agent_card_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY fetched_at DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return row["material_fingerprint"] if row else ""


def _policy(row: dict[str, Any]) -> dict[str, Any]:
    for column in ("allowed_skills", "data_sharing", "limits"):
        value = row[column]
        row[column] = json.loads(value) if isinstance(value, (str, bytes)) else value
    return row
