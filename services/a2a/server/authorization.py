"""授权重新检查与撤销后的处理策略。

提交时通过不代表执行时仍然成立：授权判断与撤销之间存在时间窗。因此信任评估
在五个节点重复执行，而不是只在提交时做一次。

* ``submission``  提交闸门：网关在建任务之前执行，未授权的请求不产生任务记录。
* ``queue``       任务进入执行队列之前。
* ``claim``       真正开始执行（创建内部 Run）之前。
* ``resume``      任务恢复执行（对已有任务再次发消息）之前。
* ``high_risk``   执行需要新的高风险权限（进入审批暂停）时。

撤销后怎么办必须显式建模，不能默认「所有操作都能安全中断」：

* ``immediate``  立即取消内部 Run。
* ``safe_stop``  等到下一个步骤边界再取消，让已经在执行的工具调用走完；
  一直没有边界时由硬上限兜底强制取消。

两种模式都会把任务落到 ``revoked`` 状态并写明原因，不会留下「协议还在跑、
授权已经没了」的任务。
"""
from __future__ import annotations

import uuid
from typing import Any

from services.a2a import identity, trust

#: 重新检查点。写入审计时用同一个名字，便于回答「这次拒绝发生在哪个节点」。
CHECKPOINTS = ("submission", "queue", "claim", "resume", "high_risk")


class Decision:
    """一次重新检查的结果。

    ``kind`` 区分「从来没有过授权」与「授权被撤销」：前者是拒绝，后者是撤销，
    两者在状态机里落到不同的终态，审计上也不能混为一谈。
    """

    __slots__ = ("allowed", "reason", "policy_id", "checkpoint", "kind")

    def __init__(
        self, allowed: bool, reason: str, policy_id: str | None, checkpoint: str,
        kind: str = "rejected",
    ) -> None:
        self.allowed = allowed
        self.reason = reason
        self.policy_id = policy_id
        self.checkpoint = checkpoint
        self.kind = kind

    def __bool__(self) -> bool:
        return self.allowed


def evaluate(
    db,
    *,
    tenant_id: str,
    organization_id: str,
    agent_id: str | None,
    skill_id: str,
    data_classification: str,
    checkpoint: str,
) -> Decision:
    """在指定节点重新判断一次授权。

    除了 Trust Center 的策略，这里还会复查组织状态与 Agent 归属：组织被停用、
    Agent 被解绑，都属于「授权已经不在了」，即使策略行还写着 active。
    """
    if checkpoint not in CHECKPOINTS:
        raise ValueError(f"未知的检查点：{checkpoint}")
    organization = identity.get_organization(db, tenant_id, organization_id)
    if organization is None:
        return Decision(False, "组织不存在", None, checkpoint)
    if organization["status"] != "active":
        return Decision(False, f"组织已{organization['status']}", None, checkpoint, kind="revoked")
    if agent_id is None:
        return Decision(False, "令牌未声明调用方 Agent", None, checkpoint)
    decision = trust.evaluate(
        db,
        tenant_id=tenant_id,
        organization_id=organization_id,
        agent_id=agent_id,
        skill_id=skill_id,
        data_classification=data_classification,
    )
    if decision.allowed:
        return Decision(True, decision.reason, decision.policy_id, checkpoint, kind="allow")
    kind = "rejected"
    if decision.policy_id:
        policy = trust.get_policy(db, tenant_id, decision.policy_id)
        # 策略存在但不再 active：这是撤销（suspended / revoked / 回到待审核），
        # 不是「从未授权」。
        if policy is not None and policy["status"] != "active":
            kind = "revoked"
    return Decision(False, decision.reason, decision.policy_id, checkpoint, kind=kind)


def ensure_bridge_user(db, *, tenant_id: str, organization: dict[str, Any]) -> str:
    """外部组织在 IPX 内部的记账主体。

    内部 Run 必须有归属用户，Run / Trace / Cost Ledger 才能回答「这次执行是谁的」。
    桥接用户没有任何角色与权限，也不参与登录：它只把外部身份映射到内部身份，
    让审计链完整。
    """
    existing = organization.get("bridge_user_id")
    if existing:
        return str(existing)
    user_id = str(uuid.uuid4())
    email = f"a2a-bridge+{organization['slug']}@ipx.internal"
    db.execute(
        "INSERT INTO users(id,tenant_id,email,display_name,password_hash,status) "
        "VALUES(?,?,?,?,?,'active') ON CONFLICT (tenant_id, email) DO NOTHING",
        (user_id, tenant_id, email, f"A2A Bridge · {organization['name']}", "!a2a-bridge-no-login"),
    )
    row = db.execute(
        "SELECT id FROM users WHERE tenant_id=? AND email=?", (tenant_id, email)
    ).fetchone()
    if row is None:
        raise RuntimeError("无法创建 A2A 桥接用户")
    db.execute(
        "UPDATE a2a_organizations SET bridge_user_id=?, updated_at=now() WHERE tenant_id=? AND id=?",
        (str(row["id"]), tenant_id, organization["id"]),
    )
    db.commit()
    return str(row["id"])
