"""E2E-06-02b：把规则提取的经验写成治理候选（不自动生效）。

只做一件事：``Lesson`` → ``memory_candidates`` 的 ``pending`` 行。

约定：
* 复用现有候选表与审批模型，不新建第二套 Memory 系统；
* ``kind`` 映射到 V142 扩展后的词表（experience / failure / constraint / procedure）；
* ``dedupe_hash`` 就是规则的 ``fingerprint``，重复运行幂等；
* ``scope='project'`` + ``project_id`` / ``source_session_id`` 让项目级经验不被记成
  某个人的偏好；
* **没有 actor 的经验不落候选**：候选必须有可归属的人来审批，缺归属时只保留在
  证据层（``experience_events``）等待人工处理；
* 候选状态一律 ``pending``：本模块不 approve、不写 ``agent_memories``。
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import uuid
from typing import Any, Iterable

from services.experience import extraction, rules

EXTRACTOR = "experience-rules-v1"
MAX_CONTENT = 2000

#: Lesson 类型 → memory_candidates.kind（V142 扩词表）。
KIND_MAP = {
    rules.SUCCESS_PATH: "experience",
    rules.FAILURE_CAUSE: "failure",
    rules.RECOVERY_METHOD: "procedure",
    rules.CONSTRAINT_CANDIDATE: "constraint",
    rules.PROCEDURE_CANDIDATE: "procedure",
}


def content_for(lesson: rules.Lesson) -> str:
    return f"{lesson.title}：{lesson.detail}"[:MAX_CONTENT]


def _content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def persist_lessons(
    db, tenant_id: str, lessons: Iterable[rules.Lesson]
) -> dict[str, int]:
    """写入 pending 候选；返回计数，绝不抛业务异常给调用方。"""
    counts = {"lessons": 0, "inserted": 0, "duplicates": 0, "skipped_no_owner": 0}
    for lesson in lessons:
        counts["lessons"] += 1
        owner = (lesson.actor_user_id or "").strip()
        if not owner:
            counts["skipped_no_owner"] += 1
            continue
        kind = KIND_MAP.get(lesson.kind)
        if kind is None:
            counts["skipped_no_owner"] += 1
            continue
        content = content_for(lesson)
        inserted = db.execute(
            "INSERT INTO memory_candidates("
            "id,tenant_id,user_id,agent_id,conversation_id,run_id,kind,content,"
            "content_hash,confidence,extractor,model,dedupe_hash,project_id,"
            "source_session_id,scope"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (tenant_id, dedupe_hash) DO NOTHING",
            (
                str(uuid.uuid4()),
                tenant_id,
                owner,
                None,
                None,
                None,
                kind,
                content,
                _content_hash(content),
                max(0.0, min(1.0, float(lesson.confidence))),
                EXTRACTOR,
                "",
                lesson.fingerprint,
                lesson.project_id,
                lesson.session_id,
                "project" if lesson.session_id or lesson.project_id else "user",
            ),
        ).rowcount
        counts["inserted" if inserted else "duplicates"] += 1
    return counts


def extract_and_persist(db, tenant_id: str, *, limit: int = 500) -> dict[str, Any]:
    events = extraction.load_events(db, tenant_id, limit=limit)
    lessons = extraction.extract(events)
    counts = persist_lessons(db, tenant_id, lessons)
    db.commit()
    return {"events": len(events), **counts}


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - 运维入口
    parser = argparse.ArgumentParser(description="把经验写成 pending 候选")
    parser.add_argument("--tenant", required=True, help="租户 UUID")
    parser.add_argument("--limit", type=int, default=500, help="读取最近 N 条事件")
    parser.add_argument("--apply", action="store_true", help="真正写库（默认只预览）")
    args = parser.parse_args(argv)

    from services.api import database

    db = database.connect(args.tenant)
    try:
        if args.apply:
            print(extract_and_persist(db, args.tenant, limit=args.limit))
            return 0
        events = extraction.load_events(db, args.tenant, limit=args.limit)
        lessons = extraction.extract(events)
        preview = [
            {
                "kind": KIND_MAP.get(item.kind),
                "content": content_for(item),
                "confidence": item.confidence,
                "owner": item.actor_user_id,
                "dedupe_hash": item.fingerprint,
            }
            for item in lessons
        ]
        print({"events": len(events), "candidates": preview})
        return 0
    finally:
        db.close()


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
