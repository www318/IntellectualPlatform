"""A2A Agent Registry：外部 Agent 的登记、Card 版本留档与能力检索。

登记是「记下来」，不是「信任它」：本模块写入的 Agent 一律处于 ``discovered``
状态，只有 Trust Center 能提升为 ``active``。远端 Task 与本地 Run 的映射、
组织身份与凭证都不在这里。
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from a2a.types import AgentCard

from services.a2a.protocol import card_hash, card_to_dict, material_changes, material_fingerprint

#: Card 缓存有效期。过期只表示需要重新取，不代表对方能力已变化。
DEFAULT_CARD_TTL_SECONDS = 24 * 3600

#: 列表接口的硬上限，避免一次查询把整个注册表拉出来。
MAX_LIST_LIMIT = 200


def register_card(
    db,
    *,
    tenant_id: str,
    card: AgentCard,
    source: str,
    source_url: str = "",
    created_by: str | None = None,
    ttl_seconds: int = DEFAULT_CARD_TTL_SECONDS,
    agent_id: str | None = None,
) -> dict[str, Any]:
    """按 Agent Card 登记或更新一个外部 Agent。

    同一租户内以接口地址作为 Agent 身份：Card 声明的任一地址命中已有记录即视为
    同一个 Agent 的新版本，而不是新建一条。``agent_id`` 用于刷新已登记的 Agent：
    此时即使对方换了端点也更新同一条记录，而不是另起一条。返回 ``created`` 与
    ``card_changed`` 供调用方决定是否需要人工复核。
    """
    card_json = card_to_dict(card)
    digest = card_hash(card_json)
    fingerprint = material_fingerprint(card_json)
    endpoints = [interface.url for interface in card.supported_interfaces]
    if agent_id is None:
        agent_id = _find_agent_by_endpoints(db, tenant_id, endpoints)
    created = agent_id is None
    previous_endpoints: set[str] = set()
    previous_card = None if created else _latest_card_json(db, tenant_id, agent_id)

    if created:
        agent_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO a2a_agents(id,tenant_id,agent_name,agent_description,agent_version,"
            "agent_type,registration_source,status,created_by) "
            "VALUES(?,?,?,?,?,'external',?,'discovered',?)",
            (agent_id, tenant_id, card.name, card.description, card.version, source, created_by),
        )
    else:
        previous_endpoints = {
            row["endpoint_url"]
            for row in db.execute(
                "SELECT endpoint_url FROM a2a_agent_interfaces WHERE tenant_id=? AND agent_id=?",
                (tenant_id, agent_id),
            ).fetchall()
        }
        # 端点被换掉意味着原先批准的地址不再成立，状态退回未信任。
        # 这里没有信任策略可查，只能保守处理：宁可重新审核，不可沿用旧授权。
        status = "discovered" if set(endpoints) != previous_endpoints else None
        db.execute(
            "UPDATE a2a_agents SET agent_name=?, agent_description=?, agent_version=?, "
            "updated_at=now(), status=COALESCE(?, status) WHERE tenant_id=? AND id=?",
            (card.name, card.description, card.version, status, tenant_id, agent_id),
        )
        db.execute("DELETE FROM a2a_agent_interfaces WHERE tenant_id=? AND agent_id=?", (tenant_id, agent_id))
        db.execute("DELETE FROM a2a_agent_skills WHERE tenant_id=? AND agent_id=?", (tenant_id, agent_id))

    _replace_interfaces(db, tenant_id, agent_id, card)
    _replace_skills(db, tenant_id, agent_id, card)

    latest = _latest_card_hash(db, tenant_id, agent_id)
    card_changed = latest is not None and latest != digest
    changes = material_changes(previous_card, card_json) if previous_card else []
    db.execute(
        "INSERT INTO a2a_agent_card_versions(id,tenant_id,agent_id,card_json,card_hash,version,"
        "source_url,fetched_at,expires_at,material_fingerprint) VALUES(?,?,?,?,?,?,?,now(),?,?) "
        "ON CONFLICT (agent_id, card_hash) DO UPDATE SET fetched_at=now(), expires_at=EXCLUDED.expires_at",
        (
            str(uuid.uuid4()), tenant_id, agent_id, card_json, digest, card.version, source_url,
            datetime.now(UTC) + timedelta(seconds=ttl_seconds), fingerprint,
        ),
    )
    db.commit()
    return {
        "agent_id": agent_id,
        "created": created,
        "card_changed": card_changed,
        "endpoints_changed": not created and set(endpoints) != previous_endpoints,
        "card_hash": digest,
        "material_fingerprint": fingerprint,
        "material_changes": changes,
    }


def list_agents(
    db,
    tenant_id: str,
    *,
    query: str | None = None,
    status: str | None = None,
    source: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """按名称、描述或技能检索已登记的 Agent。

    相似度只用于「找到候选」，不能决定是否可以委派：任何委派都要另行通过信任
    与权限校验，这里不做、也无法做那件事。
    """
    sql = ["SELECT * FROM a2a_agents WHERE tenant_id=?"]
    params: list[Any] = [tenant_id]
    if status:
        sql.append("AND status=?")
        params.append(status)
    if source:
        sql.append("AND registration_source=?")
        params.append(source)
    if query:
        pattern = f"%{query.strip()}%"
        sql.append(
            "AND (agent_name ILIKE ? OR agent_description ILIKE ? OR EXISTS ("
            "SELECT 1 FROM a2a_agent_skills s WHERE s.tenant_id=a2a_agents.tenant_id "
            "AND s.agent_id=a2a_agents.id AND (s.skill_id ILIKE ? OR s.name ILIKE ? "
            "OR s.description ILIKE ? OR s.tags::text ILIKE ?)))"
        )
        params.extend([pattern] * 6)
    sql.append("ORDER BY created_at DESC LIMIT ?")
    params.append(max(1, min(int(limit), MAX_LIST_LIMIT)))
    return [dict(row) for row in db.execute(" ".join(sql), params).fetchall()]


def get_agent(db, tenant_id: str, agent_id: str) -> dict[str, Any] | None:
    """Agent 详情：接口、技能、最新 Card 与健康状态。"""
    agent = db.execute(
        "SELECT * FROM a2a_agents WHERE tenant_id=? AND id=?", (tenant_id, agent_id)
    ).fetchone()
    if agent is None:
        return None
    interfaces = [
        {**dict(row), "transport_config": _json(row["transport_config"])}
        for row in db.execute(
            "SELECT * FROM a2a_agent_interfaces WHERE tenant_id=? AND agent_id=? "
            "ORDER BY priority DESC, created_at ASC",
            (tenant_id, agent_id),
        ).fetchall()
    ]
    skills = [
        {
            **dict(row),
            "tags": _json(row["tags"]),
            "input_modes": _json(row["input_modes"]),
            "output_modes": _json(row["output_modes"]),
        }
        for row in db.execute(
            "SELECT * FROM a2a_agent_skills WHERE tenant_id=? AND agent_id=? ORDER BY skill_id",
            (tenant_id, agent_id),
        ).fetchall()
    ]
    card = db.execute(
        "SELECT card_json, card_hash, material_fingerprint, version, source_url, fetched_at, expires_at "
        "FROM a2a_agent_card_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY fetched_at DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    health = db.execute(
        "SELECT health_status, last_checked_at, latency_ms, last_error FROM a2a_agent_health "
        "WHERE tenant_id=? AND agent_id=?",
        (tenant_id, agent_id),
    ).fetchone()
    return {
        **dict(agent),
        "interfaces": interfaces,
        "skills": skills,
        "card": {**dict(card), "card_json": _json(card["card_json"])} if card else None,
        "health": dict(health) if health else None,
    }


def assign_organization(db, tenant_id: str, agent_id: str, organization_id: str | None) -> None:
    """把 Agent 归属到某个合作组织，或解除归属。

    归属是「这个 Agent 声称属于谁」的事实记录，本身不产生信任；能否委派由
    Trust Center 的策略决定。
    """
    db.execute(
        "UPDATE a2a_agents SET organization_id=?, updated_at=now() WHERE tenant_id=? AND id=?",
        (organization_id, tenant_id, agent_id),
    )
    db.commit()


def record_health(
    db,
    tenant_id: str,
    agent_id: str,
    *,
    healthy: bool,
    latency_ms: int | None = None,
    error: str = "",
) -> None:
    """记录一次健康探测结果；每个 Agent 只保留最近一次。"""
    db.execute(
        "INSERT INTO a2a_agent_health(agent_id,tenant_id,health_status,last_checked_at,latency_ms,last_error) "
        "VALUES(?,?,?,now(),?,?) ON CONFLICT (agent_id) DO UPDATE SET "
        "health_status=EXCLUDED.health_status, last_checked_at=now(), "
        "latency_ms=EXCLUDED.latency_ms, last_error=EXCLUDED.last_error",
        (agent_id, tenant_id, "healthy" if healthy else "unhealthy", latency_ms, error[:1000]),
    )
    db.commit()


def _find_agent_by_endpoints(db, tenant_id: str, endpoints: list[str]) -> str | None:
    if not endpoints:
        return None
    placeholders = ",".join("?" for _ in endpoints)
    row = db.execute(
        f"SELECT agent_id FROM a2a_agent_interfaces WHERE tenant_id=? "
        f"AND endpoint_url IN ({placeholders}) ORDER BY created_at ASC LIMIT 1",
        [tenant_id, *endpoints],
    ).fetchone()
    return row["agent_id"] if row else None


def _replace_interfaces(db, tenant_id: str, agent_id: str, card: AgentCard) -> None:
    # Card 声明顺序即优先级：第一个接口是对方推荐的主传输方式。
    for index, interface in enumerate(card.supported_interfaces):
        transport_config = {"tenant": interface.tenant} if interface.tenant else {}
        db.execute(
            "INSERT INTO a2a_agent_interfaces(id,tenant_id,agent_id,endpoint_url,protocol_binding,"
            "protocol_version,transport_config,priority,status) VALUES(?,?,?,?,?,?,?,?,'active')",
            (
                str(uuid.uuid4()), tenant_id, agent_id, interface.url, interface.protocol_binding,
                interface.protocol_version, transport_config,
                len(card.supported_interfaces) - index,
            ),
        )


def _replace_skills(db, tenant_id: str, agent_id: str, card: AgentCard) -> None:
    for skill in card.skills:
        db.execute(
            "INSERT INTO a2a_agent_skills(id,tenant_id,agent_id,skill_id,name,description,tags,"
            "input_modes,output_modes) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, agent_id, skill.id, skill.name, skill.description,
                list(skill.tags), list(skill.input_modes), list(skill.output_modes),
            ),
        )


def _latest_card_hash(db, tenant_id: str, agent_id: str) -> str | None:
    row = db.execute(
        "SELECT card_hash FROM a2a_agent_card_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY fetched_at DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return row["card_hash"] if row else None


def _latest_card_json(db, tenant_id: str, agent_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT card_json FROM a2a_agent_card_versions WHERE tenant_id=? AND agent_id=? "
        "ORDER BY fetched_at DESC LIMIT 1",
        (tenant_id, agent_id),
    ).fetchone()
    return _json(row["card_json"]) if row else None


def _json(value: Any) -> Any:
    """jsonb 列由驱动按原文返回字符串，读出去之前必须解析成结构。"""
    if isinstance(value, (str, bytes)):
        return json.loads(value)
    return value
