"""E2E-06-02a：从 ``experience_events`` 规则提取经验（只读）。

边界：
* 只读证据层，不写任何候选表；持久化与治理在 E2E-06-02b / 06-03；
* 按 ``session_id`` 聚成链路（没有 session 时按来源对象聚合），再交给
  :mod:`services.experience.rules` 做确定性判断；
* 不做 LLM 归纳，不产生权限语义。

命令行（只读检查）：

    python3 -m services.experience.extraction --tenant <tenant_id> --limit 200
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Iterable

from services.experience import rules

MAX_EVENTS = 5000


def load_events(db, tenant_id: str, *, limit: int = 2000) -> list[dict[str, Any]]:
    """读取最近的事件（升序返回，便于复算链路顺序）。"""
    size = max(1, min(int(limit), MAX_EVENTS))
    rows = db.execute(
        "SELECT id,source_type,source_id,event,dedupe_key,project_id,session_id,"
        "worktree_id,actor_user_id,payload,occurred_at FROM experience_events "
        "WHERE tenant_id=? ORDER BY occurred_at DESC, id DESC LIMIT ?",
        (tenant_id, size),
    ).fetchall()
    events: list[dict[str, Any]] = []
    for row in reversed(rows):
        payload = row["payload"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {}
        summary = payload.get("summary") if isinstance(payload, dict) else {}
        events.append(
            {
                "id": str(row["id"]),
                "source_type": row["source_type"],
                "source_id": str(row["source_id"]),
                "event": row["event"],
                "dedupe_key": row["dedupe_key"],
                "project_id": str(row["project_id"]) if row["project_id"] else None,
                "session_id": str(row["session_id"]) if row["session_id"] else None,
                "worktree_id": str(row["worktree_id"]) if row["worktree_id"] else None,
                "actor_user_id": str(row["actor_user_id"]) if row["actor_user_id"] else None,
                "occurred_at": str(row["occurred_at"]),
                "summary": summary if isinstance(summary, dict) else {},
            }
        )
    return events


def group_events(events: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """一条交付链路一个组：优先 session，其次来源对象。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in events:
        session = item.get("session_id")
        key = (
            f"session:{session}"
            if session
            else f"{item.get('source_type')}:{item.get('source_id')}"
        )
        groups.setdefault(str(key), []).append(item)
    return groups


def extract(events: Iterable[dict[str, Any]]) -> list[rules.Lesson]:
    """事件 → 经验；输出按 (session, kind, title) 稳定排序。"""
    lessons: list[rules.Lesson] = []
    for key, group in group_events(events).items():
        lessons.extend(rules.evaluate_chain(group))
    return sorted(
        lessons,
        key=lambda item: (item.session_id or "", item.kind, item.title),
    )


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 运维只读入口
    parser = argparse.ArgumentParser(description="规则提取经验（只读）")
    parser.add_argument("--tenant", required=True, help="租户 UUID")
    parser.add_argument("--limit", type=int, default=500, help="读取最近 N 条事件")
    args = parser.parse_args(argv)

    from services.api import database

    db = database.connect(args.tenant)
    try:
        events = load_events(db, args.tenant, limit=args.limit)
    finally:
        db.close()
    lessons = extract(events)
    print(
        json.dumps(
            {
                "events": len(events),
                "lessons": [
                    {
                        "kind": item.kind,
                        "title": item.title,
                        "detail": item.detail,
                        "confidence": item.confidence,
                        "session_id": item.session_id,
                        "sources": list(item.sources),
                        "evidence": item.evidence,
                        "fingerprint": item.fingerprint,
                    }
                    for item in lessons
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
