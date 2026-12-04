"""A2A Trust Center：组织信任、Agent 信任、Skill 授权与数据共享策略。

信任是分级而不是一级：信任组织不等于信任它的每个 Agent，信任某个 Agent 也不
等于允许它执行所有 Skill。一条策略覆盖「一个组织 + 至多一个 Agent + 至多一个
Skill」，三个维度都可以留空，留空的维度表示「这一级不设限」。

决策遵循 **Deny Override**：作用域内的所有策略都必须同意，任何一条策略里的显式
拒绝都不能被更宽松的授权覆盖；数据级别取最严格交集；过期策略一律拒绝并要求
重新审批，不会自动回退到更宽的一级。这比「Agent 级策略替换组织级策略」更保守，
但跨组织场景里保守才是对的：组织说「这家合作方不许碰 restricted 数据」，
Agent 级策略不应该能把它绕过去。

默认拒绝贯穿全流程：策略创建后是 ``pending``，必须显式批准；撤销立即生效；
远端 Card 发生实质性变更后，Agent 级策略回到 ``pending``，重新审核之前不产生
任何授权。
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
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
    skill_id: str | None = None,
    allowed_skills: list[str] | None = None,
    denied_skills: list[str] | None = None,
    data_sharing: dict[str, bool] | None = None,
    limits: dict[str, Any] | None = None,
    allow_files: bool = False,
    allow_async: bool = True,
    allow_push: bool = False,
    expires_at: datetime | None = None,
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
    denied = list(denied_skills or [])
    overlap = sorted(set(denied) & set(allowed_skills or []))
    if overlap:
        # 同时允许又拒绝同一个技能，策略本身就自相矛盾：拒绝必须赢，
        # 但这种策略不该被创建出来让人误以为它有授权含义。
        raise TrustError(f"技能同时出现在允许与拒绝列表中：{', '.join(overlap)}")
    skill_id = (skill_id or "").strip() or None
    if skill_id is not None:
        _require_skill_exists(db, tenant_id, skill_id)
    if agent_id is not None:
        _require_agent_in_organization(db, tenant_id, agent_id, organization_id)
    policy_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO a2a_trust_policies(id,tenant_id,organization_id,agent_id,skill_id,status,"
        "allowed_skills,denied_skills,data_sharing,limits,allow_files,allow_async,allow_push,"
        "expires_at,created_by) VALUES(?,?,?,?,?,'pending',?,?,?,?,?,?,?,?,?)",
        (
            policy_id, tenant_id, organization_id, agent_id, skill_id, allowed_skills or [], denied,
            sharing, limits or {}, allow_files, allow_async, allow_push, expires_at, created_by,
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

    决策规则（Deny Override）：

    1. 收集作用域内的所有策略：组织级、Agent 级与本次请求对应技能的 Skill 级。
       只有在更具体的一级不存在策略时，授权才完全由更宽的一级决定。
    2. 任何一条策略处于非 active 状态（待审核 / 停用 / 撤销）都是拒绝，不能被
       另一条更宽松的策略覆盖。
    3. 任何一条策略已过期都是拒绝：过期是「授权到期，需要重新审批」，不是
       「从未存在过」。把过期策略当成不存在，会让一条收窄的限制在到期之后悄悄
       变成更宽的权限。
    4. 任何一条策略显式拒绝该技能（denied_skills）都是拒绝。
    5. 技能必须出现在每一条策略的 allowed_skills 里；Skill 级授权不能绕过
       Agent 级授权。
    6. 数据级别取最严格交集：只要有一条策略不允许，就不允许。
    """
    agent = db.execute(
        "SELECT id, organization_id FROM a2a_agents WHERE tenant_id=? AND id=?",
        (tenant_id, agent_id),
    ).fetchone()
    if agent is None:
        return Decision(False, "Agent 未登记")
    if agent["organization_id"] != organization_id:
        return Decision(False, "Agent 不属于该组织")

    rows = db.execute(
        "SELECT * FROM a2a_trust_policies WHERE tenant_id=? AND organization_id=? "
        "AND (agent_id=? OR agent_id IS NULL) AND (skill_id IS NULL OR skill_id=?) "
        "ORDER BY skill_id NULLS FIRST, agent_id NULLS FIRST",
        (tenant_id, organization_id, agent_id, skill_id),
    ).fetchall()
    applicable = [_policy(dict(row)) for row in rows]
    if not applicable:
        return Decision(False, "未建立信任关系")

    now = datetime.now(UTC)
    for policy in applicable:
        if policy["status"] != "active":
            reason = policy["review_reason"] or ""
            return Decision(
                False,
                f"信任策略状态为 {policy['status']}{'：' + reason if reason else ''}",
                policy["id"],
            )
        expires_at = policy["expires_at"]
        if expires_at is not None and _aware(expires_at) <= now:
            # fail-closed：过期策略必须重新审批才能继续生效，绝不自动回退到
            # 更宽的一级。
            return Decision(False, "信任策略已过期，需要重新审批", policy["id"])

    if not skill_id:
        return Decision(False, "未指定要执行的 Skill", applicable[0]["id"])
    if data_classification not in DATA_CLASSIFICATIONS:
        return Decision(False, f"未知的数据级别：{data_classification}", applicable[0]["id"])

    for policy in applicable:
        if skill_id in policy["denied_skills"]:
            return Decision(False, f"Skill 被策略显式拒绝：{skill_id}", policy["id"])
    for policy in applicable:
        if not policy["allowed_skills"]:
            return Decision(False, "策略未授权任何 Skill", policy["id"])
        if skill_id not in policy["allowed_skills"]:
            return Decision(False, f"Skill 未获授权：{skill_id}", policy["id"])
    for policy in applicable:
        if not policy["data_sharing"].get(data_classification, False):
            return Decision(
                False, f"数据级别 {data_classification} 未获授权共享", policy["id"]
            )

    return Decision(True, "已授权", applicable[-1]["id"])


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


def _require_skill_exists(db, tenant_id: str, skill_id: str) -> None:
    """Skill 级策略的作用域必须是真实存在的内部技能。

    写错技能名的策略会静默失效：它既不授权也不拒绝，等于这一级从来没有设限。
    对一条打算用来拒绝的策略来说，这种静默失效就是越权通道。
    """
    row = db.execute(
        "SELECT id FROM skill_definitions WHERE tenant_id=? AND name=?", (tenant_id, skill_id)
    ).fetchone()
    if row is None:
        raise TrustError(f"技能不存在：{skill_id}")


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
    for column in ("allowed_skills", "denied_skills"):
        value = row.get(column)
        row[column] = json.loads(value) if isinstance(value, (str, bytes)) else (value or [])
    for column in ("data_sharing", "limits"):
        value = row.get(column)
        row[column] = json.loads(value) if isinstance(value, (str, bytes)) else (value or {})
    return row


def _aware(value: datetime) -> datetime:
    """数据库返回的时间可能没有时区信息；统一成 UTC 才能和 now() 比较。"""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
