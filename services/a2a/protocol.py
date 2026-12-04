"""A2A 协议基线：Agent Card 的解析、校验、序列化与变更哈希。

协议对象一律来自官方 ``a2a-sdk``（Apache-2.0），IPX 不另立一套消息结构。
本模块只补 SDK 不负责的两件事：把「这张 Card 能不能被 IPX 接受」讲清楚，
以及给 Card 一个稳定的哈希用于变更检测。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from a2a.client.card_resolver import parse_agent_card
from a2a.types import AgentCard
from a2a.utils import constants
from a2a.utils.errors import InvalidParamsError
from a2a.utils.proto_utils import validate_proto_required_fields
from google.protobuf.json_format import MessageToDict, ParseError

#: 协议兼容基线。Agent Card 声明的主版本必须与它一致，0.3 的 Card 会被拒绝，
#: 而不是被兼容层悄悄改写成 1.0 的形状。
PROTOCOL_VERSION = constants.PROTOCOL_VERSION_CURRENT
PROTOCOL_MAJOR = PROTOCOL_VERSION.split(".", 1)[0]

#: 标准发现入口。
AGENT_CARD_WELL_KNOWN_PATH = constants.AGENT_CARD_WELL_KNOWN_PATH

#: Agent Card 里允许出现的协议绑定。IPX 目前只实现了登记与发现，声明其它
#: 绑定的 Agent 仍可登记，但真正发起调用前必须先实现对应传输。
SUPPORTED_BINDINGS = frozenset(item.value for item in constants.TransportProtocol)

#: 登记时允许的最大技能数，防止一张 Card 塞进无上限的能力清单。
MAX_SKILLS = 200


class InvalidAgentCard(ValueError):
    """Agent Card 不符合 A2A 1.0 的语义要求。"""


def card_from_dict(data: Any) -> AgentCard:
    """把远端返回的 JSON 解析成官方 ``AgentCard``。

    解析交给 SDK 的 ``parse_agent_card``，它同时负责旧字段到 1.0 结构的映射；
    未知字段一律忽略，语义校验集中在 :func:`validate_card`。
    """
    if not isinstance(data, dict):
        raise InvalidAgentCard("Agent Card 必须是 JSON 对象")
    try:
        card = parse_agent_card(data)
    except (ParseError, ValueError, TypeError, AttributeError) as error:
        raise InvalidAgentCard(f"Agent Card 无法解析：{error}") from error
    validate_card(card)
    return card


def card_to_dict(card: AgentCard) -> dict[str, Any]:
    """官方 ``AgentCard`` 的协议原生 JSON（camelCase）。"""
    return MessageToDict(card)


def card_hash(card_json: dict[str, Any]) -> str:
    """Card 内容的稳定哈希，用于判断远端是否改过能力或端点。

    这是变更检测哈希，不是签名规范化：Agent Card 签名走 SDK 的 JCS 实现，
    两者用途不同，不要互相替代。
    """
    canonical = json.dumps(card_json, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


#: 决定「这张 Card 的授权含义是否变了」的维度。端点只是其中一项：远端可以在
#: 地址不变的情况下新增 Skill 或改掉安全声明，只比较 URL 会把这些变化漏掉。
MATERIAL_DIMENSIONS = {
    "identity": "Agent 身份",
    "interfaces": "Endpoint / 协议版本",
    "skills": "Skill 集合",
    "securitySchemes": "安全声明",
    "securityRequirements": "安全要求",
}


def material_fingerprint(card_json: dict[str, Any]) -> str:
    """Card 中会影响授权判断的部分的指纹。

    与 :func:`card_hash` 的区别：后者用于「内容是否完全一致」，本函数用于
    「是否需要重新审核信任」。描述文案、图标、文档链接这类不影响授权的改动
    不会让已批准的信任失效。
    """
    canonical = json.dumps(
        _material(card_json), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def material_changes(old: dict[str, Any] | None, new: dict[str, Any]) -> list[str]:
    """列出两张 Card 之间发生变化的授权维度，供复核时说明原因。"""
    before, after = _material(old or {}), _material(new)
    return [label for key, label in MATERIAL_DIMENSIONS.items() if before[key] != after[key]]


def _material(card_json: dict[str, Any]) -> dict[str, Any]:
    interfaces = sorted(
        [item.get("url", ""), item.get("protocolBinding", ""), item.get("protocolVersion", "")]
        for item in card_json.get("supportedInterfaces") or []
    )
    return {
        "identity": card_json.get("name", ""),
        "interfaces": interfaces,
        "skills": sorted((item.get("id") or "") for item in card_json.get("skills") or []),
        "securitySchemes": card_json.get("securitySchemes") or {},
        "securityRequirements": card_json.get("securityRequirements") or [],
    }


def validate_card(card: AgentCard) -> None:
    """拒绝 IPX 不能安全登记的 Agent Card。

    校验的是「登记后会不会误导后续的能力匹配与委派」，不是把 proto 再实现一遍：
    必填字段交给 SDK 的 required-field 校验，这里只补语义规则。
    """
    try:
        validate_proto_required_fields(card)
    except InvalidParamsError as error:
        raise InvalidAgentCard(f"Agent Card 缺少必填字段：{_required_detail(error)}") from error

    for interface in card.supported_interfaces:
        if not _is_https_url(interface.url):
            raise InvalidAgentCard(f"接口地址必须是 https 绝对地址：{interface.url!r}")
        if interface.protocol_binding not in SUPPORTED_BINDINGS:
            raise InvalidAgentCard(
                f"未知的 protocolBinding：{interface.protocol_binding!r}"
            )
        major = (interface.protocol_version or "").split(".", 1)[0]
        if major != PROTOCOL_MAJOR:
            raise InvalidAgentCard(
                f"接口协议版本 {interface.protocol_version!r} 与基线 {PROTOCOL_VERSION} 不兼容"
            )

    if len(card.skills) > MAX_SKILLS:
        raise InvalidAgentCard(f"技能数量超过上限 {MAX_SKILLS}")

    seen: set[str] = set()
    for skill in card.skills:
        if not skill.id.strip():
            raise InvalidAgentCard("技能 id 不能为空")
        if skill.id in seen:
            raise InvalidAgentCard(f"技能 id 重复：{skill.id}")
        seen.add(skill.id)

    for requirement in card.security_requirements:
        for scheme in requirement.schemes:
            if scheme not in card.security_schemes:
                raise InvalidAgentCard(f"securityRequirements 引用了未声明的方案：{scheme}")


def _is_https_url(url: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit((url or "").strip())
    return parts.scheme == "https" and bool(parts.hostname)


def _required_detail(error: InvalidParamsError) -> str:
    """把 SDK 的必填字段错误压成一行，注册接口要能直接告诉用户缺了什么。"""
    problems = (error.data or {}).get("errors") or []
    rendered = [f"{item.get('field')}: {item.get('message')}" for item in problems]
    return "; ".join(rendered) or str(error)
