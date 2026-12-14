"""IPX Context：确定性时序事实抽取。

只识别两类企业最常见的关系，目标是可解释、可回放，不做泛化抽取：

- ``X 负责/主管/分管 Y`` → ``RESPONSIBLE_FOR``
- ``X 担任/出任/任 Y（职位）`` → ``HOLDS_POSITION``

时间来自同一句话中的日期（``自 2025 年 1 月起``、``2025-01-01``、
``至 2026 年 3 月``）；没有日期时用文档时间作为 ``valid_from``。
抽取结果按句保存，避免跨句拼出错误的主客体关系。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime

_ENTITY = r"[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9·\-]{1,15}?"
#: 客体允许单空格（例如 “IPX 项目”），但遇到标点或 “的” 就截断。
_OBJECT = r"[^\s，。；,;、的][^，。；,;、的]{0,29}"

RESPONSIBLE = re.compile(
    rf"(?P<subject>{_ENTITY})\s*(?P<predicate>负责|主管|分管)\s*(?P<object>{_OBJECT})"
)
POSITION = re.compile(
    rf"(?P<subject>{_ENTITY})\s*(?P<predicate>担任|出任|任)\s*"
    r"(?P<object>[^\s，。；,;、的][^，。；,;、的]{0,24}(?:经理|总监|主管|负责人|部长|总裁|CEO|CTO|CFO))"
)
SENTENCE = re.compile(r"[^。；;\n]+[。；;]?")
_CN_DATE = re.compile(r"(?P<year>\d{4})\s*年\s*(?P<month>\d{1,2})\s*月(?:\s*(?P<day>\d{1,2})\s*日)?")
_ISO_DATE = re.compile(r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})")

PREDICATES: dict[str, re.Pattern[str]] = {
    "RESPONSIBLE_FOR": RESPONSIBLE,
    "HOLDS_POSITION": POSITION,
}

PREDICATE_LABELS = {"RESPONSIBLE_FOR": "负责", "HOLDS_POSITION": "担任"}

#: 制度性泛化主体，不是企业实体，抽成事实只会制造噪声。
GENERIC_SUBJECTS = {"员工", "公司", "部门", "各部门", "本单位", "用户", "客户", "本制度", "本政策"}
#: 谓词前的否定词（“王五不再负责”）。
_NEGATION = re.compile(r"(不再|停止|尚未|未|不)$")


@dataclass(frozen=True)
class FactCandidate:
    subject: str
    predicate: str
    object: str
    valid_from: datetime
    valid_to: datetime | None
    confidence: float
    quote: str
    start_offset: int
    end_offset: int


def _dates(sentence: str) -> list[tuple[int, datetime]]:
    found: list[tuple[int, datetime]] = []
    for match in _ISO_DATE.finditer(sentence):
        found.append((match.start(), datetime(int(match["year"]), int(match["month"]), int(match["day"]), tzinfo=UTC)))
    for match in _CN_DATE.finditer(sentence):
        if any(abs(match.start() - position) <= 1 for position, _ in found):
            continue
        found.append((match.start(), datetime(
            int(match["year"]), int(match["month"]), int(match["day"] or 1), tzinfo=UTC,
        )))
    found.sort(key=lambda item: item[0])
    return found


def _window(sentence: str, default_from: datetime) -> tuple[datetime, datetime | None]:
    dates = _dates(sentence)
    if len(dates) >= 2:
        valid_from, valid_to = dates[0][1], dates[1][1]
        return (valid_from, valid_to) if valid_to > valid_from else (valid_from, None)
    if len(dates) == 1:
        position, moment = dates[0]
        prefix = sentence[max(0, position - 4):position]
        if re.search(r"(至|到|截止)$", prefix):
            return default_from, moment
        return moment, None
    return default_from, None


def extract_facts(text: str, *, default_from: datetime | None = None) -> list[FactCandidate]:
    """按句子抽取候选事实；同一 (主, 谓, 宾, 起始日) 只保留一条。"""
    fallback = default_from or datetime.now(UTC)
    results: list[FactCandidate] = []
    seen: set[tuple[str, str, str, str]] = set()
    for sentence_match in SENTENCE.finditer(text or ""):
        sentence = sentence_match.group(0)
        valid_from, valid_to = _window(sentence, fallback)
        quote = sentence.strip()[:500]
        dated = bool(_dates(sentence))
        for predicate, pattern in PREDICATES.items():
            for match in pattern.finditer(sentence):
                subject = match.group("subject").strip()
                obj = match.group("object").strip()
                if not subject or not obj or subject == obj:
                    continue
                if subject in GENERIC_SUBJECTS:
                    continue
                # 否定句（“不再负责/未担任”）不是事实；看谓词前的前缀。
                if _NEGATION.search(sentence[:match.start("predicate")]):
                    continue
                key = (subject, predicate, obj, valid_from.date().isoformat())
                if key in seen:
                    continue
                seen.add(key)
                results.append(FactCandidate(
                    subject=subject,
                    predicate=predicate,
                    object=obj,
                    valid_from=valid_from,
                    valid_to=valid_to,
                    confidence=0.7 if dated else 0.55,
                    quote=quote,
                    start_offset=sentence_match.start() + match.start(),
                    end_offset=sentence_match.start() + match.end(),
                ))
    return results
