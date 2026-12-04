"""IPX Context Engine：时序事实抽取与查询（纯算法层）。

只提供 extract_facts / extract_facts_llm 等无服务依赖的抽取能力。上下文装配、
token 预算与快照在 services/context_engine；两个同名目录是分层，不是重复。
"""
from __future__ import annotations

from packages.context_engine.extractor import FactCandidate, extract_facts
from packages.context_engine.llm_extractor import extract_facts_llm, merge_candidates, parse_extraction_response

__all__ = [
    "FactCandidate", "extract_facts",
    "extract_facts_llm", "merge_candidates", "parse_extraction_response",
]
