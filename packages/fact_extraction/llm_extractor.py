"""IPX Context：LLM 结构化事实抽取通道与双通道合并仲裁（Phase 2）。

规则通道（``extractor.py``）只认两类谓词、零误抽；本模块用 LLM 做开放域
三元组抽取，输出与 ``FactCandidate`` 同形的候选。两条通道的产物经
``merge_candidates`` 合并仲裁后走候选审批（``memory_governance``）入库，
LLM 通道**不直接写 facts**——模型的误抽停在 pending，由人裁决。

设计要点：

* 抽取结果必须能回放：prompt 固定、temperature=0、解析严格校验字段；
* 置信度校准：规则命中 0.55/0.7，LLM 通道一律 ≤0.65，双通道同键命中
  才有投票加成（``VOTE_BONUS``），单通道的开放域断言永远压不过规则证据；
* 冲突不去重：同主体同谓词的不同取值都保留为候选，交给
  ``fact_conflicts`` 的检测与人工裁决（Phase 1 已建）。
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any, Protocol

from packages.fact_extraction.extractor import FactCandidate

#: 双通道同键命中的投票加成；单边不加。
VOTE_BONUS = 0.1
#: LLM 单通道置信度上限，低于规则通道的日期证据（0.7）。
LLM_CONFIDENCE_CAP = 0.65

FACT_EXTRACTION_PROMPT = """你是一个企业事实抽取器。从用户给出的文本中抽取结构化的三元组事实，\
每条事实形如（主体, 谓词, 客体, 生效时间, 失效时间）。

抽取规则：
1. 只抽取文本中明确陈述的关系，禁止推测、禁止把"协助/帮助/参与"当成"负责"。
2. 否定句（不再负责、未担任、尚未）不是事实，跳过。
3. 主体必须是具体的人或组织，禁止"员工/公司/部门"这类泛化主体。
4. 时间优先取句中的日期（2025-01-01 或 2025 年 1 月）；只有"至 X"时生效时间为未知 \
（用文档时间），失效时间为该日期；都没有时生效时间用文档时间。
5. 谓词用简洁的英文大写下划线格式（如 RESPONSIBLE_FOR、HOLDS_POSITION、\
REPORTS_TO、LOCATED_IN、OWNS），开放域不限于这些。

只输出 JSON，不要解释，格式：
{"facts": [{"subject": "...", "predicate": "...", "object": "...", \
"valid_from": "YYYY-MM-DD", "valid_to": "YYYY-MM-DD 或 null", \
"confidence": 0.0 到 1.0, "quote": "原文依据片段"}]}
"""


class _ChatLike(Protocol):
    def complete(self, messages: list[dict[str, str]], **kwargs) -> Any: ...


def build_messages(text: str, *, default_from: datetime | None = None) -> list[dict[str, str]]:
    fallback = (default_from or datetime.now(UTC)).date().isoformat()
    return [
        {"role": "system", "content": FACT_EXTRACTION_PROMPT},
        {"role": "user", "content": f"文档时间：{fallback}\n\n文本：\n{text}"},
    ]


def _json_payload(text: str) -> dict[str, Any]:
    """容忍 ```json 围栏与前后废话，取第一个可解析的 JSON 对象。"""
    stripped = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.DOTALL)
    if fenced:
        stripped = fenced.group(1)
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("llm extraction response has no JSON object")
    return json.loads(stripped[start : end + 1])


def _parse_date(value: Any) -> datetime | None:
    if value in (None, "", "null"):
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"invalid date: {value!r}") from error
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def parse_extraction_response(text: str, *, default_from: datetime | None = None) -> list[FactCandidate]:
    """把 LLM 的 JSON 回复解析成 ``FactCandidate``；字段非法的条目整条丢弃。"""
    payload = _json_payload(text)
    raw_items = payload.get("facts")
    if not isinstance(raw_items, list):
        raise ValueError("llm extraction response misses the 'facts' list")
    fallback = default_from or datetime.now(UTC)
    if fallback.tzinfo is None:
        fallback = fallback.replace(tzinfo=UTC)
    candidates: list[FactCandidate] = []
    seen: set[tuple[str, str, str, str]] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        try:
            subject = str(item.get("subject") or "").strip()
            predicate = str(item.get("predicate") or "").strip().upper()
            object_value = str(item.get("object") or "").strip()
            if not subject or not predicate or not object_value or subject == object_value:
                continue
            if len(subject) > 200 or len(predicate) > 64 or len(object_value) > 500:
                continue
            valid_from = _parse_date(item.get("valid_from")) or fallback
            valid_to = _parse_date(item.get("valid_to"))
            if valid_to is not None and valid_to <= valid_from:
                valid_to = None
            raw_confidence = float(item.get("confidence") or 0.5)
            confidence = max(0.0, min(LLM_CONFIDENCE_CAP, raw_confidence))
            quote = str(item.get("quote") or "").strip()[:500]
            key = (subject, predicate, object_value, valid_from.date().isoformat())
            if key in seen:
                continue
            seen.add(key)
        except (TypeError, ValueError):
            continue
        candidates.append(FactCandidate(
            subject=subject,
            predicate=predicate,
            object=object_value,
            valid_from=valid_from,
            valid_to=valid_to,
            confidence=confidence,
            quote=quote,
            start_offset=0,
            end_offset=0,
        ))
    return candidates


def extract_facts_llm(
    text: str,
    client: _ChatLike,
    *,
    default_from: datetime | None = None,
) -> list[FactCandidate]:
    """调用 LLM 抽取开放域事实候选；client 为 ``ChatClient`` 兼容对象。"""
    if client is None:
        return []
    result = client.complete(
        build_messages(text, default_from=default_from),
        temperature=0.0,
        max_tokens=1200,
    )
    raw = result.text if hasattr(result, "text") else str(result)
    return parse_extraction_response(raw, default_from=default_from)


def _candidate_key(candidate: FactCandidate) -> tuple[str, str, str, str, str]:
    return (
        candidate.subject,
        candidate.predicate,
        candidate.object,
        candidate.valid_from.date().isoformat(),
        candidate.valid_to.date().isoformat() if candidate.valid_to else "",
    )


def merge_candidates(
    rule_candidates: list[FactCandidate],
    llm_candidates: list[FactCandidate],
) -> list[FactCandidate]:
    """双通道合并仲裁：同键命中投票加成，异键保留（冲突交给裁决）。

    同键（主/谓/宾/时间窗全等）时只留一条：置信度取高者加 ``VOTE_BONUS``
    （上限 0.95），quote 优先规则通道（可回放的原文位置）。
    """
    merged: dict[tuple[str, str, str, str, str], FactCandidate] = {}
    order: list[tuple[str, str, str, str, str]] = []
    for group in (rule_candidates, llm_candidates):
        for candidate in group:
            key = _candidate_key(candidate)
            existing = merged.get(key)
            if existing is None:
                merged[key] = candidate
                order.append(key)
                continue
            boosted = min(0.95, max(existing.confidence, candidate.confidence) + VOTE_BONUS)
            quote = existing.quote or candidate.quote
            merged[key] = FactCandidate(
                subject=existing.subject,
                predicate=existing.predicate,
                object=existing.object,
                valid_from=existing.valid_from,
                valid_to=existing.valid_to,
                confidence=boosted,
                quote=quote,
                start_offset=existing.start_offset,
                end_offset=existing.end_offset,
            )
    return [merged[key] for key in order]
