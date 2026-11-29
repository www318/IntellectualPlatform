"""Agent Memory v1: owner-scoped long-term memories.

Memories are deliberately small and deterministic: explicit user preferences
and instructions, or patterns extracted from a question. Document snippets are
not stored here; enterprise facts stay in ``facts`` and inherit document ACL.
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import UTC, datetime, timedelta

MAX_CONTEXT_MEMORIES = 20
MAX_CONTENT_CHARS = 2000
DEFAULT_TTL_DAYS = 90

_PATTERNS = (
    (re.compile(r"(?:请)?记住[：:，,\s]*(?P<content>[^\n。；;]{2,200})"), "instruction"),
    (re.compile(r"以后(?:请|都|回答时)?[：:，,\s]*(?P<content>[^\n。；;]{2,200})"), "instruction"),
    (re.compile(r"我的偏好(?:是|为)[：:，,\s]*(?P<content>[^\n。；;]{2,200})"), "preference"),
    (re.compile(r"不要忘记[：:，,\s]*(?P<content>[^\n。；;]{2,200})"), "instruction"),
)


def content_hash(content: str) -> str:
    normalized = re.sub(r"\s+", " ", content.strip()).casefold()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _ttl_days() -> int:
    try:
        return max(1, int(os.getenv("IPX_AGENT_MEMORY_TTL_DAYS", str(DEFAULT_TTL_DAYS))))
    except ValueError:
        return DEFAULT_TTL_DAYS


def extract_candidates(question: str) -> list[dict[str, str]]:
    """Deterministic extraction of explicit remember/preference phrases."""
    raw: list[dict[str, str]] = []
    seen: set[str] = set()
    for pattern, kind in _PATTERNS:
        for match in pattern.finditer(question or ""):
            content = match.group("content").strip(" 。；;，,")
            if len(content) < 2 or content in seen:
                continue
            seen.add(content)
            raw.append({"kind": kind, "content": content[:MAX_CONTENT_CHARS]})
    # Overlapping patterns ("以后回答..." and "回答...") describe the same
    # instruction; keep only the longer, more specific phrasing.
    found: list[dict[str, str]] = []
    for item in sorted(raw, key=lambda value: len(value["content"]), reverse=True):
        if any(item["content"] in kept["content"] for kept in found):
            continue
        found.append(item)
    return found


def store_memory(
    db,
    tenant_id: str,
    user_id: str,
    content: str,
    *,
    kind: str = "preference",
    agent_id: str | None = None,
    conversation_id: str | None = None,
    run_id: str | None = None,
    confidence: float = 0.8,
    source: str = "explicit",
    expires_at: datetime | None = None,
) -> str | None:
    """Insert one memory unless an identical active row already exists."""
    content = (content or "").strip()[:MAX_CONTENT_CHARS]
    if len(content) < 2:
        raise ValueError("memory content is too short")
    digest = content_hash(content)
    existing = db.execute(
        "SELECT id FROM agent_memories WHERE tenant_id=? AND user_id=? AND content_hash=? "
        "AND status='active' AND agent_id IS NOT DISTINCT FROM ?",
        (tenant_id, user_id, digest, agent_id),
    ).fetchone()
    if existing:
        return None
    memory_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO agent_memories(id,tenant_id,user_id,agent_id,conversation_id,run_id,kind,"
        "content,content_hash,confidence,source,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            memory_id, tenant_id, user_id, agent_id, conversation_id, run_id, kind,
            content, digest, max(0.0, min(1.0, float(confidence))), source, expires_at,
        ),
    )
    return memory_id


def remember_from_question(
    db,
    tenant_id: str,
    user_id: str,
    agent_id: str | None,
    conversation_id: str | None,
    run_id: str | None,
    question: str,
) -> int:
    """Extract and persist explicit memory phrases from a user question."""
    written = 0
    expires_at = datetime.now(UTC) + timedelta(days=_ttl_days())
    for candidate in extract_candidates(question):
        if store_memory(
            db, tenant_id, user_id, candidate["content"],
            kind=candidate["kind"], agent_id=agent_id,
            conversation_id=conversation_id, run_id=run_id,
            confidence=0.6, source="extracted", expires_at=expires_at,
        ):
            written += 1
    if written:
        db.commit()
    return written


def load_memories(
    db,
    tenant_id: str,
    user_id: str,
    agent_id: str | None = None,
    limit: int = MAX_CONTEXT_MEMORIES,
    all_agents: bool = False,
) -> list[dict]:
    """Active, non-expired memories for one owner.

    A user-global memory is always eligible; an Agent-scoped memory only when
    that Agent is the caller. Another user's memories are never loaded.
    """
    if agent_id:
        clause, params = "AND (agent_id IS NULL OR agent_id=?)", [tenant_id, user_id, agent_id]
    elif all_agents:
        clause, params = "", [tenant_id, user_id]
    else:
        clause, params = "AND agent_id IS NULL", [tenant_id, user_id]
    rows = db.execute(
        "SELECT id,user_id,agent_id,conversation_id,run_id,kind,content,confidence,source,"
        "status,expires_at,created_at,updated_at FROM agent_memories "
        "WHERE tenant_id=? AND user_id=? AND status='active' "
        "AND (expires_at IS NULL OR expires_at > now()) "
        f"{clause} ORDER BY created_at DESC LIMIT ?",
        (*params, max(1, min(limit, 100))),
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for key in ("id", "user_id", "agent_id", "conversation_id", "run_id"):
            item[key] = str(item[key]) if item[key] else None
        result.append(item)
    return result


def memory_context(
    db,
    tenant_id: str,
    user_id: str | None,
    agent_id: str | None = None,
    limit: int = MAX_CONTEXT_MEMORIES,
) -> str:
    """Prompt block for the memories that may shape this Agent run."""
    if not user_id:
        return ""
    memories = load_memories(db, tenant_id, user_id, agent_id, limit)
    if not memories:
        return ""
    lines = ["# 长期记忆", "以下是用户明确要求记住或此前确认的偏好，回答时应遵守："]
    for item in memories:
        lines.append(f"- [{item['kind']}] {item['content']}")
    return "\n".join(lines)
