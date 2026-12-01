"""Web 规范检索的运行时类型。

字段与 ``docs/specs/ipx-web-engineering-skill/spec.md`` §4.4 对齐：``Guide`` 是
单篇指南的不可变快照，``GuideMatch`` 是检索命中的评分结果；``SearchResult`` /
``TriggerDecision`` 携带可解释信息，方便写入 bundle trace 与 run event。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass(frozen=True, slots=True)
class Guide:
    """单篇指南；同一 release 内不可变。"""

    release_id: str
    slug: str
    title: str
    summary: str
    body: str
    fallback: str
    tags: tuple[str, ...]
    technologies: tuple[str, ...]
    environments: tuple[str, ...]
    applies_to: tuple[str, ...]
    baseline: Mapping[str, Any] = field(default_factory=dict)
    checks: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    safety: Mapping[str, Any] = field(default_factory=dict)
    source_path: str = ""
    source_url: str = ""
    content_hash: str = ""
    char_count: int = 0


@dataclass(frozen=True, slots=True)
class GuideMatch:
    """一条检索命中；``score`` 与 ``matched_terms`` 用于解释排序。"""

    guide: Guide
    score: int
    title_hits: int
    matched_terms: tuple[str, ...] = ()
    excluded_reason: str = ""


@dataclass(frozen=True, slots=True)
class TriggerDecision:
    """触发引擎的结论；``reasons`` 逐项可读，便于排查「为什么没查规范」。"""

    triggered: bool
    score: int
    reasons: tuple[str, ...]
    technologies: tuple[str, ...]
    environment: str
    explicit: bool


@dataclass(frozen=True, slots=True)
class TaskHint:
    """调用方可选传入的任务线索；P0 只用问题文本，P1 再补路径与环境。"""

    paths: tuple[str, ...] = ()
    technologies: tuple[str, ...] = ()
    environment: str = "web"
    explicit: bool = False


@dataclass(frozen=True, slots=True)
class GuidanceFinding:
    """一条确定性检查发现（P1 规则包输出）。"""

    rule_id: str
    kind: str
    severity: str
    guide_slug: str
    guide_hash: str
    file: str
    line: int
    excerpt: str
    message: str
    fix_hint: str


@dataclass(frozen=True, slots=True)
class GuidanceReport:
    """一次静态检查的报告；``limits`` 固定说明它不是完整审计。"""

    release_id: str
    environment: str
    scanned: Mapping[str, int] = field(default_factory=dict)
    summary: Mapping[str, int] = field(default_factory=dict)
    findings: tuple[GuidanceFinding, ...] = ()
    limits: str = ""


@dataclass(frozen=True, slots=True)
class SearchResult:
    """检索结果；``excluded`` 是达到阈值但因 limit 未返回的条数。"""

    matches: tuple[GuideMatch, ...] = ()
    queried_terms: tuple[str, ...] = ()
    excluded: int = 0
    elapsed_ms: int = 0
