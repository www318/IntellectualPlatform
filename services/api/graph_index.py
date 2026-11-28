"""实体抽取与文档关联写入（最小知识图谱）。

不引入分词依赖：中文按标点切成片段后抽取 2–4 字窗口并按出现频次筛选，
拉丁文/型号按单词抽取。这样「同一实体被多篇文档提到」即可支撑一跳邻居扩展。
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from collections import Counter

logger = logging.getLogger("ipx.graph")

LATIN = re.compile(r"[A-Za-z][A-Za-z0-9._-]{2,}")
HAN = re.compile(r"[\u4e00-\u9fff]{2,}")
#: 常见虚词/连接词，作为 2 字窗口时不应成为实体。
FUNCTION_CHARS = set("的了着和与及或是在有为对从到把被将就都也还但而并且所其这那哪")
STOP_TERMS = {
    "我们", "你们", "他们", "可以", "需要", "进行", "通过", "根据", "对于",
    "相关", "以上", "以下", "一个", "不是", "没有", "如果", "因为", "所以",
    "这个", "那个", "以及", "并且", "同时", "其他", "目前", "其中",
}


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def enabled() -> bool:
    return _truthy(os.getenv("IPX_GRAPH_ENABLED", "false"))


def _max_entities() -> int:
    try:
        return max(8, int(os.getenv("IPX_GRAPH_MAX_ENTITIES", "64")))
    except ValueError:
        return 64


def extract_entities(text: str, limit: int | None = None) -> list[str]:
    """抽取候选实体，按频次与长度排序，大小写不敏感去重。"""
    counts: Counter[str] = Counter()
    display: dict[str, str] = {}

    def add(token: str) -> None:
        key = token.casefold()
        if key in STOP_TERMS:
            return
        counts[key] += 1
        display.setdefault(key, token)

    for token in LATIN.findall(text or ""):
        add(token)

    for run in HAN.findall(text or ""):
        for size in (2, 3, 4):
            for start in range(0, len(run) - size + 1):
                gram = run[start:start + size]
                if gram in STOP_TERMS:
                    continue
                if size == 2 and any(char in FUNCTION_CHARS for char in gram):
                    continue
                add(gram)

    ordered = sorted(counts, key=lambda key: (-counts[key], -len(key), key))
    return [display[key] for key in ordered[: limit or _max_entities()]]


def index_document_entities(db, tenant_id: str, document_id: str, content: str) -> int:
    """重建一篇文档的实体关联；未启用时零开销返回。"""
    if not enabled():
        return 0
    names = extract_entities(content)
    if not names:
        return 0
    db.execute("DELETE FROM document_entities WHERE tenant_id=? AND document_id=?", (tenant_id, document_id))
    stored = 0
    for name in names:
        db.execute(
            "INSERT INTO entities(id,tenant_id,name) VALUES(?,?,?) "
            "ON CONFLICT (tenant_id,name,entity_type) DO NOTHING",
            (str(uuid.uuid4()), tenant_id, name),
        )
        row = db.execute(
            "SELECT id FROM entities WHERE tenant_id=? AND name=? AND entity_type='term'",
            (tenant_id, name),
        ).fetchone()
        if not row:
            continue
        db.execute(
            "INSERT INTO document_entities(tenant_id,document_id,entity_id,weight) VALUES(?,?,?,1.0) "
            "ON CONFLICT DO NOTHING",
            (tenant_id, document_id, str(row["id"])),
        )
        stored += 1
    db.commit()
    logger.info("indexed graph entities document=%s entities=%d", document_id, stored)
    return stored
