"""IPX 对外发布的 Agent Card。

Card 不是手写的清单，而是从真实注册表推导出来的：只有「已发布、已启用、并且
确实有内部 Agent 能执行」的 Skill 才会出现在 Card 上。没有执行者的 Skill 一旦
发布出去，就是在对合作方承诺一个不存在的能力。

发布前会做两件事：重新计算实质性指纹（身份、Endpoint、Skill、安全声明、安全
要求），以及确认 Card 里声明的 Endpoint 确实是本进程挂载的路由。
"""
from __future__ import annotations

import uuid
from typing import Any

from a2a.types import AgentCard
from a2a.utils import constants

from services.a2a import protocol
from services.a2a.server import config

#: 对外只暴露租户级技能。个人、部门与 Agent 私有技能属于内部资产，
#: 跨组织调用没有理由看到它们。
PUBLISHED_SKILL_SCOPES = ("enterprise", "public")

#: 本实现真正支持的输入 / 输出模式。声明得越窄，SDK 的输入模式校验越能挡住
#: 「对方发来一份文件」这类未授权载荷。
INPUT_MODES = ["text/plain"]
OUTPUT_MODES = ["text/plain"]

#: Card 版本描述的是「A2A Server 这一层的能力」，与 IPX 平台版本无关。
CARD_VERSION = "1.0.0"


class CardError(RuntimeError):
    """Agent Card 无法发布。"""


def rpc_path(tenant_slug: str) -> str:
    return f"/a2a/{tenant_slug}/rpc"


def card_path(tenant_slug: str) -> str:
    return f"/a2a/{tenant_slug}{constants.AGENT_CARD_WELL_KNOWN_PATH}"


def eligible_skills(db, tenant_id: str) -> list[dict[str, Any]]:
    """能被跨组织调用的内部技能，以及每个技能的执行者。

    「有执行者」是硬条件：技能已发布但没有任何启用它的活跃 Agent 时，它对外
    不可调用，因此也不出现在 Card 上。
    """
    scopes = ", ".join("?" for _ in PUBLISHED_SKILL_SCOPES)
    rows = db.execute(
        "SELECT d.id, d.name, d.description, d.version, "
        "(SELECT MIN(a.name) FROM agent_definitions a "
        "  JOIN agent_skill_bindings b ON b.tenant_id=a.tenant_id AND b.agent_id=a.id "
        "  WHERE a.tenant_id=d.tenant_id AND b.skill_id=d.id AND b.enabled AND a.status='active') "
        "  AS agent_name "
        f"FROM skill_definitions d "
        f"WHERE d.tenant_id=? AND d.enabled AND d.status='published' AND d.scope IN ({scopes}) "
        "ORDER BY d.name",
        (tenant_id, *PUBLISHED_SKILL_SCOPES),
    ).fetchall()
    return [
        dict(row) for row in rows
        # 协议要求 Skill 必须带描述：没有描述的技能无法让合作方判断它做什么，
        # 与其替它编一段，不如不发布。
        if row["agent_name"] and (row["description"] or "").strip()
    ]


def resolve_agent(db, tenant_id: str, skill_name: str) -> dict[str, Any] | None:
    """按 A2A Skill id（内部技能名）选出执行它的内部 Agent。

    选择是确定的（按 Agent 名称排序取第一个），因为同一个技能由多个 Agent 提供
    时，跨组织调用没有理由让对方猜「这次会落到谁身上」。
    """
    row = db.execute(
        "SELECT a.id, a.name FROM agent_definitions a "
        "JOIN agent_skill_bindings b ON b.tenant_id=a.tenant_id AND b.agent_id=a.id "
        "JOIN skill_definitions d ON d.tenant_id=b.tenant_id AND d.id=b.skill_id "
        "WHERE a.tenant_id=? AND a.status='active' AND b.enabled "
        "AND d.enabled AND d.status='published' AND d.name=? "
        "ORDER BY a.name LIMIT 1",
        (tenant_id, skill_name),
    ).fetchone()
    return dict(row) if row else None


def resolve_skill(db, tenant_id: str, skill_name: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT id, name, description, version FROM skill_definitions "
        "WHERE tenant_id=? AND name=? AND enabled AND status='published'",
        (tenant_id, skill_name),
    ).fetchone()
    return dict(row) if row else None


def build_card(db, *, tenant_id: str, tenant_slug: str, tenant_name: str) -> AgentCard:
    """按真实注册表生成 IPX 的 Agent Card。"""
    base_url = config.public_base_url()
    if not base_url:
        raise CardError("未配置 IPX_A2A_PUBLIC_BASE_URL，无法发布真实 Endpoint")
    skills = eligible_skills(db, tenant_id)
    if not skills:
        # 协议要求 Card 至少声明一个 Skill。没有可对外提供的能力时正确做法是
        # 不发布，而不是发一张空 Card 让对方以为这里有 Agent。
        raise CardError("没有可对外发布的技能（技能未发布、未启用，或没有内部 Agent 能执行）")
    card_json = {
        "name": f"IPX Agent Team ({tenant_name or tenant_slug})",
        "description": (
            "IPX 企业知识与 Agent 平台对外提供的 Agent 服务。"
            "调用方必须在 SendMessage 的 metadata.skillId 中指定要执行的技能，"
            "并在 metadata.dataClassification 中声明数据级别（缺省 public）。"
        ),
        "version": CARD_VERSION,
        "supportedInterfaces": [
            {
                "url": f"{base_url}{rpc_path(tenant_slug)}",
                "protocolBinding": constants.TransportProtocol.JSONRPC.value,
                "protocolVersion": constants.PROTOCOL_VERSION_CURRENT,
                "tenant": tenant_slug,
            }
        ],
        "capabilities": {
            "streaming": config.streaming_enabled(),
            "pushNotifications": False,
            "extendedAgentCard": False,
        },
        "securitySchemes": {
            "partnerBearer": {
                "httpAuthSecurityScheme": {
                    "description": (
                        "Bearer JWT：由合作组织自己登记的 issuer 签发，IPX 按该组织登记的 "
                        f"JWKS 验签。必须携带 aud={config.audience()} 与 scope "
                        f"{' '.join(config.REQUIRED_SCOPES)}；只接受 RS/ES 非对称算法。"
                    ),
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                }
            }
        },
        "securityRequirements": [
            {"schemes": {"partnerBearer": {"list": list(config.REQUIRED_SCOPES)}}}
        ],
        "defaultInputModes": list(INPUT_MODES),
        "defaultOutputModes": list(OUTPUT_MODES),
        "skills": [
            {
                "id": skill["name"],
                "name": skill["name"],
                "description": skill["description"] or "",
                "tags": ["ipx", "enterprise"],
                "inputModes": list(INPUT_MODES),
                "outputModes": list(OUTPUT_MODES),
            }
            for skill in skills
        ],
    }
    return protocol.card_from_dict(card_json)


def verify_published_endpoint(card: AgentCard, mounted_paths: set[str]) -> None:
    """确认 Card 声明的 Endpoint 确实是本进程挂载的路由。

    这是「发布前验证端点可用」的结构性检查：地址拼错、路由没挂载、或者
    部署换了前缀，都会在发布时被拦下，而不是等对方调用时 404。
    """
    for interface in card.supported_interfaces:
        path = interface.url.split("://", 1)[-1].split("/", 1)[-1]
        path = "/" + path if not path.startswith("/") else path
        if path not in mounted_paths:
            raise CardError(f"Card 声明的 Endpoint 未挂载：{interface.url}")


def publish(db, *, tenant_id: str, card: AgentCard) -> dict[str, Any]:
    """留档一次发布，并返回实质性指纹与变更维度。

    指纹用于回答「我们对外承诺的能力变了吗」。描述文案这类改动不会改变指纹，
    技能、端点与安全声明的变化会。
    """
    card_json = protocol.card_to_dict(card)
    digest = protocol.card_hash(card_json)
    fingerprint = protocol.material_fingerprint(card_json)
    previous = db.execute(
        "SELECT card_json, material_fingerprint FROM a2a_published_cards "
        "WHERE tenant_id=? ORDER BY published_at DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()
    changes: list[str] = []
    if previous is not None:
        previous_json = previous["card_json"]
        if isinstance(previous_json, (str, bytes)):
            import json

            previous_json = json.loads(previous_json)
        changes = protocol.material_changes(previous_json, card_json)
    db.execute(
        "INSERT INTO a2a_published_cards(id,tenant_id,card_hash,material_fingerprint,card_json) "
        "VALUES(?,?,?,?,?) ON CONFLICT (tenant_id, card_hash) DO UPDATE SET "
        "material_fingerprint=EXCLUDED.material_fingerprint, published_at=now()",
        (str(uuid.uuid4()), tenant_id, digest, fingerprint, card_json),
    )
    db.commit()
    return {
        "card_hash": digest,
        "material_fingerprint": fingerprint,
        "material_changes": changes,
        "skills": len(card.skills),
    }
