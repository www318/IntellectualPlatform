"""IPX Fact Extraction：时序事实抽取（纯算法层）。

只提供 extract_facts / extract_facts_llm 等无服务依赖的抽取能力。原名
``packages.context_engine``；为消除与 ``services/context_engine`` 的同名目录
歧义，已重命名为 ``packages.fact_extraction``。上下文装配、token 预算与快照
仍在 services/context_engine。
"""
from __future__ import annotations

from packages.fact_extraction.extractor import FactCandidate, extract_facts
from packages.fact_extraction.llm_extractor import extract_facts_llm, merge_candidates, parse_extraction_response

__all__ = [
    "FactCandidate", "extract_facts",
    "extract_facts_llm", "merge_candidates", "parse_extraction_response",
]
