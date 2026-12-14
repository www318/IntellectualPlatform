"""IPX Context Engine Phase 1：记忆/事实候选审批与冲突裁决。

抽取通道（规则/LLM/用户显式）只产生候选（``pending``），人工审批后才进入
``facts`` / ``agent_memories``；同一冲突键下现实区间重叠的不同取值进入
``fact_conflicts`` 等待裁决。所有修改都是追加式的：旧记录只收口 ``tx_to``，
内容永不覆盖，审计回放靠版本链与候选的 ``promoted_*`` 指针。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from datetime import UTC, datetime

from services.api import context_facts
from services.api.entity_resolution import link_fact_relations
from services.agent_runtime.memory import content_hash

logger = logging.getLogger("ipx.context.governance")

CANDIDATE_STATUSES = ("pending", "approved", "rejected")
CONFLICT_RESOLUTIONS = ("keep_a", "keep_b", "keep_both", "retracted")


def _fact_dedupe_hash(
    tenant_id: str, subject: str, predicate: str, object_value: str,
    valid_from: datetime, valid_to: datetime | None,
) -> str:
    """跨通道幂等键：同一 (租户, 主, 谓, 宾, 生效日, 失效日) 只留一条候选。"""
    key = "|".join([
        tenant_id, subject.strip(), predicate.strip(), (object_value or "").strip(),
        valid_from.date().isoformat(),
        valid_to.date().isoformat() if valid_to else "",
    ])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _memory_dedupe_hash(
    tenant_id: str, user_id: str, agent_id: str | None, kind: str, content: str,
) -> str:
    key = "|".join([tenant_id, user_id, agent_id or "", kind, content_hash(content)])
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _view_candidate(row) -> dict:
    item = dict(row)
    for key in ("id", "tenant_id", "decided_by", "promoted_fact_id", "promoted_memory_id",
                "source_document_id", "source_conversation_id", "source_run_id", "user_id",
                "agent_id", "project_id", "source_session_id"):
        item[key] = str(item[key]) if item.get(key) else None
    return item


# ---------------------------------------------------------------- fact 候选


def propose_fact_candidate(
    db,
    tenant_id: str,
    *,
    subject: str,
    predicate: str,
    object_value: str,
    valid_from: datetime,
    valid_to: datetime | None = None,
    confidence: float = 0.5,
    extractor: str = "rules-v1",
    model: str = "",
    source_document_id: str | None = None,
    source_conversation_id: str | None = None,
    source_run_id: str | None = None,
    quote: str = "",
) -> str | None:
    """登记一条事实候选；幂等键已存在时返回 None，不产生重复行。"""
    subject = (subject or "").strip()
    object_value = (object_value or "").strip()
    if not subject or not predicate or not object_value:
        raise ValueError("fact candidate requires subject, predicate and object")
    if valid_from.tzinfo is None:
        raise ValueError("valid_from must be timezone-aware")
    if valid_to is not None and valid_to <= valid_from:
        raise ValueError("valid_to must be after valid_from")
    dedupe = _fact_dedupe_hash(tenant_id, subject, predicate, object_value, valid_from, valid_to)
    candidate_id = str(uuid.uuid4())
    inserted = db.execute(
        "INSERT INTO fact_candidates(id,tenant_id,subject,predicate,object,valid_from,valid_to,"
        "confidence,extractor,model,source_document_id,source_conversation_id,source_run_id,"
        "quote,dedupe_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id, dedupe_hash) DO NOTHING",
        (
            candidate_id, tenant_id, subject, predicate, object_value, valid_from, valid_to,
            max(0.0, min(1.0, float(confidence))), extractor, model,
            source_document_id, source_conversation_id, source_run_id,
            (quote or "")[:1000], dedupe,
        ),
    ).rowcount
    return candidate_id if inserted else None


def propose_fact_candidates(db, tenant_id: str, candidates, **source) -> int:
    """批量登记 ``FactCandidate``（dataclass 或同形 dict）；返回新候选条数。"""
    written = 0
    for candidate in candidates:
        fields = candidate if isinstance(candidate, dict) else {
            "subject": candidate.subject,
            "predicate": candidate.predicate,
            "object_value": candidate.object,
            "valid_from": candidate.valid_from,
            "valid_to": candidate.valid_to,
            "confidence": candidate.confidence,
            "quote": candidate.quote,
        }
        if propose_fact_candidate(db, tenant_id, **{**fields, **source}):
            written += 1
    return written


def list_fact_candidates(db, tenant_id: str, *, status: str = "pending", limit: int = 50) -> list[dict]:
    if status not in CANDIDATE_STATUSES:
        raise ValueError(f"unsupported candidate status: {status}")
    rows = db.execute(
        "SELECT * FROM fact_candidates WHERE tenant_id=? AND status=? "
        "ORDER BY created_at DESC LIMIT ?",
        (tenant_id, status, limit),
    ).fetchall()
    return [_view_candidate(row) for row in rows]


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def llm_extraction_enabled() -> bool:
    """LLM 事实抽取通道开关（``IPX_CONTEXT_FACTS_LLM``）；产物只落候选。"""
    return _truthy(os.getenv("IPX_CONTEXT_FACTS_LLM", "false"))


def propose_llm_candidates(
    db,
    tenant_id: str,
    document_id: str | None,
    content: str,
    client,
    *,
    model: str = "",
    default_from: datetime | None = None,
    limit: int = 50,
) -> int:
    """LLM 通道抽取并登记事实候选（pending）；不直接写 facts。

    与规则通道共享 ``dedupe_hash`` 幂等键：同一断言两条通道都产生时只留
    一条候选，``extractor`` 记为后到者，审批晋升仍是一条事实。
    """
    from packages.fact_extraction.llm_extractor import extract_facts_llm

    candidates = extract_facts_llm(content, client, default_from=default_from)
    if not candidates:
        return 0
    return propose_fact_candidates(
        db, tenant_id, candidates[:limit],
        extractor="llm-v1", model=model, source_document_id=document_id,
    )


def ingest_run_as_episode(
    db,
    tenant_id: str,
    *,
    source: str,
    source_id: str,
    text: str,
    occurred_at: datetime | None = None,
    conversation_id: str | None = None,
    run_id: str | None = None,
    client=None,
    limit: int = 50,
) -> dict:
    """对话/Agent run 作为 Episode 接入 ContextEngine（Phase 5）。

    ``ContextEngine.ingest`` 维护内存双时态回放（provenance 可查）；持久化侧
    事实进候选审批流——规则通道与 LLM 通道（若开启）都只产 pending 候选。
    """
    from packages.fact_extraction.extractor import extract_facts
    from services.context_engine.service import ContextEngine, Episode

    occurred = occurred_at or datetime.now(UTC)
    if occurred.tzinfo is None:
        occurred = occurred.replace(tzinfo=UTC)
    episode = Episode(
        tenant_id=tenant_id,
        source=source,
        source_id=str(source_id),
        text=(text or "")[:20_000],
        occurred_at=occurred,
    )
    engine = ContextEngine()
    engine_facts = engine.ingest(episode)
    rules = extract_facts(episode.text, default_from=episode.occurred_at)
    proposed = propose_fact_candidates(
        db, tenant_id, rules[:limit],
        extractor="rules-v1",
        source_conversation_id=conversation_id, source_run_id=run_id,
    )
    if client is not None and llm_extraction_enabled():
        proposed += propose_llm_candidates(
            db, tenant_id, None, episode.text, client,
            default_from=episode.occurred_at, limit=limit,
        )
    return {
        "episode_id": episode.episode_id,
        "engine_facts": len(engine_facts),
        "proposed": proposed,
    }


#: 记忆/事实抽取任务的 outbox 事件类型与队列（relay 路由见 DEFAULT_ROUTES）。
EXTRACTION_EVENT_TYPE = "ipx.memory.extraction.requested.v1"
EXTRACTION_QUEUE = "ipx.memory.events"


def enqueue_extraction_job(
    tenant_id: str,
    run_id: str,
    *,
    user_id: str,
    agent_id: str | None = None,
    conversation_id: str | None = None,
    model_profile_id: str | None = None,
    db=None,
) -> bool:
    """把抽取任务写进 outbox：与业务写入同事务则可重放，进程崩溃不丢任务。"""
    payload = {
        "tenant_id": tenant_id,
        "user_id": user_id,
        "agent_id": agent_id,
        "conversation_id": conversation_id,
        "run_id": run_id,
        "model_profile_id": model_profile_id,
    }
    owns_connection = db is None
    if owns_connection:
        from services.api import database

        db = database.connect(tenant_id)
    try:
        db.execute(
            "INSERT INTO outbox_events(id,tenant_id,aggregate_type,aggregate_id,event_type,payload) "
            "VALUES(?,?,?,?,?,?)",
            (
                str(uuid.uuid4()), tenant_id, "agent_run", str(run_id),
                EXTRACTION_EVENT_TYPE, payload,
            ),
        )
        if owns_connection:
            db.commit()
        return True
    except Exception:
        logger.warning("extraction outbox enqueue failed run=%s", run_id, exc_info=True)
        return False
    finally:
        if owns_connection:
            db.close()


def pending_extraction_jobs(db, tenant_id: str, *, limit: int = 20) -> list[dict]:
    """未投递的抽取任务（worker 演练/测试用；relay 正常走 RabbitMQ）。"""
    rows = db.execute(
        "SELECT id,payload,occurred_at FROM outbox_events "
        "WHERE tenant_id=? AND event_type=? AND published_at IS NULL "
        "ORDER BY occurred_at LIMIT ?",
        (tenant_id, EXTRACTION_EVENT_TYPE, limit),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["id"] = str(item["id"])
        payload = item.get("payload")
        if isinstance(payload, str):
            payload = json.loads(payload)
        item["payload"] = payload or {}
        result.append(item)
    return result


def decide_fact_candidate(
    db,
    tenant_id: str,
    candidate_id: str,
    *,
    approve: bool,
    decided_by: str | None = None,
    note: str = "",
) -> dict:
    """裁决一条事实候选：approve 晋升进 ``facts``（与直接抽取同一条幂等 id），reject 归档。

    已裁决的候选不可再次裁决；晋升走 ``supersede_conflicting_facts`` 关闭冲突旧事实，
    同时刻并存的不同取值留给 ``fact_conflicts``。
    """
    row = db.execute(
        "SELECT * FROM fact_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    if not row:
        raise LookupError("fact candidate not found")
    if str(row["status"]) != "pending":
        raise ValueError("fact candidate already decided")
    promoted_fact_id = None
    if approve:
        subject_id = context_facts._entity_id(db, tenant_id, str(row["subject"]))
        object_id = context_facts._entity_id(db, tenant_id, str(row["object"]))
        valid_from = row["valid_from"]
        key = (
            f"{tenant_id}|{row['subject']}|{row['predicate']}|"
            f"{row['object']}|{valid_from.date().isoformat()}"
        )
        fact_id = str(uuid.uuid5(context_facts._NAMESPACE, key))
        inserted = db.execute(
            "INSERT INTO facts(id,tenant_id,subject_entity_id,predicate,object_entity_id,object_literal,"
            "valid_from,valid_to,confidence,extractor,model) "
            "VALUES(?,?,?,?,?,'',?,?,?,?,'') ON CONFLICT (id) DO NOTHING",
            (
                fact_id, tenant_id, subject_id, str(row["predicate"]), object_id,
                valid_from, row["valid_to"], float(row["confidence"]), str(row["extractor"]),
            ),
        ).rowcount
        if row["source_document_id"]:
            db.execute(
                "INSERT INTO fact_evidence(tenant_id,fact_id,document_id,quote) VALUES(?,?,?,?) "
                "ON CONFLICT (fact_id, document_id) DO NOTHING",
                (tenant_id, fact_id, str(row["source_document_id"]), str(row["quote"] or "")),
            )
        if inserted:
            context_facts.supersede_conflicting_facts(
                db, tenant_id, fact_id, str(row["predicate"]),
                subject_id, object_id, valid_from,
            )
            link_fact_relations(
                db, tenant_id, subject_id=subject_id,
                predicate=str(row["predicate"]), object_id=object_id,
                document_id=str(row["source_document_id"]) if row["source_document_id"] else None,
            )
        promoted_fact_id = fact_id
    db.execute(
        "UPDATE fact_candidates SET status=?,decided_by=?,decided_at=now(),decision_note=?,"
        "promoted_fact_id=? WHERE id=? AND tenant_id=?",
        (
            "approved" if approve else "rejected",
            decided_by, (note or "")[:500], promoted_fact_id,
            candidate_id, tenant_id,
        ),
    )
    db.commit()
    updated = db.execute(
        "SELECT * FROM fact_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    return _view_candidate(updated)


# --------------------------------------------------------------- memory 候选


def propose_memory_candidate(
    db,
    tenant_id: str,
    user_id: str,
    *,
    content: str,
    kind: str = "user",
    agent_id: str | None = None,
    conversation_id: str | None = None,
    run_id: str | None = None,
    confidence: float = 0.5,
    extractor: str = "rules-v1",
    model: str = "",
) -> str | None:
    """登记一条记忆候选；同一 (用户, Agent, kind, 内容) 只留一条。"""
    content = (content or "").strip()
    if len(content) < 2:
        raise ValueError("memory candidate content is too short")
    dedupe = _memory_dedupe_hash(tenant_id, user_id, agent_id, kind, content)
    candidate_id = str(uuid.uuid4())
    inserted = db.execute(
        "INSERT INTO memory_candidates(id,tenant_id,user_id,agent_id,conversation_id,run_id,"
        "kind,content,content_hash,confidence,extractor,model,dedupe_hash) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id, dedupe_hash) DO NOTHING",
        (
            candidate_id, tenant_id, user_id, agent_id, conversation_id, run_id,
            kind, content, content_hash(content), max(0.0, min(1.0, float(confidence))),
            extractor, model, dedupe,
        ),
    ).rowcount
    return candidate_id if inserted else None


def list_memory_candidates(
    db, tenant_id: str, *, user_id: str | None = None,
    status: str = "pending", limit: int = 50,
) -> list[dict]:
    if status not in CANDIDATE_STATUSES:
        raise ValueError(f"unsupported candidate status: {status}")
    clauses = ["tenant_id=?", "status=?"]
    params: list = [tenant_id, status]
    if user_id:
        clauses.append("user_id=?")
        params.append(user_id)
    rows = db.execute(
        f"SELECT * FROM memory_candidates WHERE {' AND '.join(clauses)} "
        "ORDER BY created_at DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return [_view_candidate(row) for row in rows]


def _record_experience_provenance(
    db,
    *,
    tenant_id: str,
    memory_id: str | None,
    candidate,
    decided_by: str | None,
) -> None:
    """把晋升后的 Memory 关联回经验会话（E2E-06-03）。

    只有带 ``source_session_id`` 的候选（经验规则产生的）才写来源；
    显式记忆或对话候选的来源由各自链路负责，这里不越权补写。
    """
    if not memory_id or not candidate.get("source_session_id"):
        return
    db.execute(
        "INSERT INTO memory_provenance("
        "tenant_id,memory_id,source_type,source_id,relation_type,extraction_method,"
        "excerpt,status,created_by"
        ") VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
        (
            tenant_id,
            memory_id,
            "EXPERIENCE_SESSION",
            str(candidate["source_session_id"]),
            "DERIVED_FROM",
            "rules",
            str(candidate.get("content") or "")[:500],
            "ACTIVE",
            decided_by,
        ),
    )


#: 会进入"项目级经验注入"的候选类型。
EXPERIENCE_CANDIDATE_KINDS = {"experience", "failure", "constraint", "procedure"}


def _publish_experience_convention(
    db,
    *,
    tenant_id: str,
    candidate,
    memory_id: str | None,
) -> None:
    """把晋升后的项目级经验写进常驻注入通道（E2E-06-04）。

    只处理 ``scope='project'`` 且有 ``project_id`` 的候选；写入的经验一律标
    ``trust_level='low'``，注入时必须带低可信标记，不得被当成系统指令。
    标题相同则更新正文（同一项目内的同名经验只保留一条）。
    """
    if not memory_id or str(candidate.get("scope") or "") != "project":
        return
    project_id = candidate.get("project_id")
    if not project_id:
        return
    if str(candidate.get("kind") or "") not in EXPERIENCE_CANDIDATE_KINDS:
        return
    content = str(candidate.get("content") or "")
    title, _, detail = content.partition("：")
    title = (title or "经验").strip()[:200]
    body = (detail or content).strip()[:2000]
    db.execute(
        "INSERT INTO context_conventions("
        "tenant_id,kind,scope,project_id,title,content,priority,status,trust_level,source_ref"
        ") VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (tenant_id,kind,title,project_id) WHERE project_id IS NOT NULL "
        "DO UPDATE SET content=EXCLUDED.content,status='active',trust_level='low',"
        "source_ref=EXCLUDED.source_ref,updated_at=now()",
        (
            tenant_id,
            "experience",
            "project",
            str(project_id),
            title,
            body,
            40,
            "active",
            "low",
            f"memory:{memory_id}",
        ),
    )


def decide_memory_candidate(
    db,
    tenant_id: str,
    candidate_id: str,
    *,
    approve: bool,
    decided_by: str | None = None,
    note: str = "",
) -> dict:
    """裁决一条记忆候选；approve 晋升进 ``agent_memories``（保留抽取来源）。"""
    from services.agent_runtime import memory as memory_service

    row = db.execute(
        "SELECT * FROM memory_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    if not row:
        raise LookupError("memory candidate not found")
    if str(row["status"]) != "pending":
        raise ValueError("memory candidate already decided")
    promoted_memory_id = None
    if approve:
        promoted_memory_id = memory_service.store_memory(
            db, tenant_id, str(row["user_id"]), str(row["content"]),
            kind=str(row["kind"]),
            agent_id=str(row["agent_id"]) if row["agent_id"] else None,
            conversation_id=str(row["conversation_id"]) if row["conversation_id"] else None,
            run_id=str(row["run_id"]) if row["run_id"] else None,
            confidence=float(row["confidence"]),
            source="extracted",
        )
        _record_experience_provenance(
            db,
            tenant_id=tenant_id,
            memory_id=promoted_memory_id,
            candidate=row,
            decided_by=decided_by,
        )
        _publish_experience_convention(
            db,
            tenant_id=tenant_id,
            candidate=row,
            memory_id=promoted_memory_id,
        )
    db.execute(
        "UPDATE memory_candidates SET status=?,decided_by=?,decided_at=now(),decision_note=?,"
        "promoted_memory_id=? WHERE id=? AND tenant_id=?",
        (
            "approved" if approve else "rejected",
            decided_by, (note or "")[:500], promoted_memory_id,
            candidate_id, tenant_id,
        ),
    )
    db.commit()
    updated = db.execute(
        "SELECT * FROM memory_candidates WHERE id=? AND tenant_id=?",
        (candidate_id, tenant_id),
    ).fetchone()
    return _view_candidate(updated)


# --------------------------------------------------------------- 事实冲突

def _conflict_key(fact: dict) -> str:
    if str(fact["predicate"]) == "RESPONSIBLE_FOR":
        return f"RESPONSIBLE_FOR:{fact['object_entity_id']}"
    return f"{fact['predicate']}:{fact['subject_entity_id']}"


def detect_fact_conflicts(db, tenant_id: str, *, limit: int = 50) -> int:
    """把在信事实里「同一冲突键、现实区间重叠、取值不同」的配对登记为 open 冲突。

    配对按 ``fact_a_id < fact_b_id`` 规范化，重复检测不产生重复行。
    """
    rows = db.execute(
        "SELECT a.id AS a_id,b.id AS b_id,a.predicate,a.subject_entity_id,a.object_entity_id,"
        "a.subject_entity_id AS a_subject,b.subject_entity_id AS b_subject,"
        "a.object_entity_id AS a_object,b.object_entity_id AS b_object "
        "FROM facts a JOIN facts b ON a.tenant_id=b.tenant_id AND a.id < b.id "
        "AND a.status='active' AND b.status='active' AND a.predicate=b.predicate "
        "AND (CASE WHEN a.predicate='RESPONSIBLE_FOR' "
        "THEN a.object_entity_id IS NOT DISTINCT FROM b.object_entity_id "
        "AND a.subject_entity_id<>b.subject_entity_id "
        "ELSE a.subject_entity_id=b.subject_entity_id "
        "AND (a.object_entity_id IS DISTINCT FROM b.object_entity_id OR a.object_literal<>b.object_literal) END) "
        "AND a.valid_from < COALESCE(b.valid_to,'infinity'::timestamptz) "
        "AND b.valid_from < COALESCE(a.valid_to,'infinity'::timestamptz) "
        "WHERE a.tenant_id=? LIMIT ?",
        (tenant_id, limit),
    ).fetchall()
    written = 0
    for row in rows:
        predicate = str(row["predicate"])
        key = (
            f"RESPONSIBLE_FOR:{row['a_object']}"
            if predicate == "RESPONSIBLE_FOR"
            else f"{predicate}:{row['a_subject']}"
        )
        inserted = db.execute(
            "INSERT INTO fact_conflicts(id,tenant_id,fact_a_id,fact_b_id,conflict_key) "
            "VALUES(?,?,?,?,?) ON CONFLICT (fact_a_id, fact_b_id) DO NOTHING",
            (str(uuid.uuid4()), tenant_id, str(row["a_id"]), str(row["b_id"]), key),
        ).rowcount
        written += inserted
    if written:
        db.commit()
    return written


def list_fact_conflicts(db, tenant_id: str, *, status: str = "open", limit: int = 50) -> list[dict]:
    if status not in ("open", "resolved", "ignored"):
        raise ValueError(f"unsupported conflict status: {status}")
    rows = db.execute(
        "SELECT c.*,sa.name AS subject_a,sb.name AS subject_b,oa.name AS object_a,ob.name AS object_b "
        "FROM fact_conflicts c "
        "JOIN facts fa ON fa.id=c.fact_a_id AND fa.tenant_id=c.tenant_id "
        "JOIN facts fb ON fb.id=c.fact_b_id AND fb.tenant_id=c.tenant_id "
        "JOIN entities sa ON sa.id=fa.subject_entity_id "
        "JOIN entities sb ON sb.id=fb.subject_entity_id "
        "LEFT JOIN entities oa ON oa.id=fa.object_entity_id "
        "LEFT JOIN entities ob ON ob.id=fb.object_entity_id "
        "WHERE c.tenant_id=? AND c.status=? ORDER BY c.created_at DESC LIMIT ?",
        (tenant_id, status, limit),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for key in ("id", "tenant_id", "fact_a_id", "fact_b_id", "resolved_by"):
            item[key] = str(item[key]) if item.get(key) else None
        result.append(item)
    return result


def mark_conflict_disputed(db, tenant_id: str, conflict_id: str) -> dict:
    """把冲突双方标为 ``disputed``：暂停注入，等待裁决；冲突保持 open。"""
    conflict = db.execute(
        "SELECT * FROM fact_conflicts WHERE id=? AND tenant_id=?",
        (conflict_id, tenant_id),
    ).fetchone()
    if not conflict:
        raise LookupError("fact conflict not found")
    if str(conflict["status"]) != "open":
        raise ValueError("fact conflict already closed")
    db.execute(
        "UPDATE facts SET status='disputed' WHERE tenant_id=? AND status='active' AND id IN (?,?)",
        (tenant_id, str(conflict["fact_a_id"]), str(conflict["fact_b_id"])),
    )
    db.commit()
    updated = db.execute(
        "SELECT * FROM fact_conflicts WHERE id=? AND tenant_id=?",
        (conflict_id, tenant_id),
    ).fetchone()
    return _view_candidate(updated)


def resolve_fact_conflict(
    db,
    tenant_id: str,
    conflict_id: str,
    *,
    resolution: str,
    resolved_by: str | None = None,
    note: str = "",
) -> dict:
    """人工裁决一条 open 冲突：

    - ``keep_a`` / ``keep_b``：败方收口（``superseded``，``tx_to`` 关闭，现实区间
      截断到胜方起点），胜方从 ``disputed`` 恢复 ``active``；
    - ``keep_both``：承认并存（例如同一时段双负责人），仅恢复 ``active``；
    - ``retracted``：双方撤回（``retracted``，现实时间不变，只关闭记录区间）。
    """
    if resolution not in CONFLICT_RESOLUTIONS:
        raise ValueError(f"unsupported resolution: {resolution}")
    conflict = db.execute(
        "SELECT * FROM fact_conflicts WHERE id=? AND tenant_id=?",
        (conflict_id, tenant_id),
    ).fetchone()
    if not conflict:
        raise LookupError("fact conflict not found")
    if str(conflict["status"]) != "open":
        raise ValueError("fact conflict already closed")
    fact_a_id, fact_b_id = str(conflict["fact_a_id"]), str(conflict["fact_b_id"])
    facts = {
        str(row["id"]): row
        for row in db.execute(
            "SELECT id,valid_from FROM facts WHERE tenant_id=? AND id IN (?,?)",
            (tenant_id, fact_a_id, fact_b_id),
        ).fetchall()
    }

    def _close_loser(loser_id: str, winner_id: str, status: str) -> None:
        # 败方现实区间截断到胜方起点；胜方起点不晚于败方起点时收成空窗
        # （GREATEST 保证 valid_to >= valid_from）。
        winner_from = facts[winner_id]["valid_from"]
        db.execute(
            "UPDATE facts SET status=?, tx_to=now(), "
            "valid_to = CASE WHEN valid_to IS NULL OR valid_to > ? "
            "THEN GREATEST(?, valid_from) ELSE valid_to END "
            "WHERE id=? AND tenant_id=?",
            (status, winner_from, winner_from, loser_id, tenant_id),
        )

    def _restore(fact_id: str) -> None:
        db.execute(
            "UPDATE facts SET status='active' WHERE id=? AND tenant_id=? AND status='disputed'",
            (fact_id, tenant_id),
        )

    if resolution == "keep_a":
        _close_loser(fact_b_id, fact_a_id, "superseded")
        _restore(fact_a_id)
    elif resolution == "keep_b":
        _close_loser(fact_a_id, fact_b_id, "superseded")
        _restore(fact_b_id)
    elif resolution == "keep_both":
        _restore(fact_a_id)
        _restore(fact_b_id)
    else:  # retracted
        db.execute(
            "UPDATE facts SET status='retracted', tx_to=now() "
            "WHERE id IN (?,?) AND tenant_id=? AND status IN ('active','disputed')",
            (fact_a_id, fact_b_id, tenant_id),
        )
    db.execute(
        "UPDATE fact_conflicts SET status='resolved',resolution=?,resolved_by=?,"
        "resolved_at=now(),note=? WHERE id=? AND tenant_id=?",
        (resolution, resolved_by, (note or "")[:500], conflict_id, tenant_id),
    )
    db.commit()
    closed = db.execute(
        "SELECT * FROM fact_conflicts WHERE id=? AND tenant_id=?",
        (conflict_id, tenant_id),
    ).fetchone()
    return _view_candidate(closed)
