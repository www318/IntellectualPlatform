"""IPX Context Engine：时序事实抽取与查询。"""
from __future__ import annotations

from packages.context_engine.extractor import FactCandidate, extract_facts

__all__ = ["FactCandidate", "extract_facts"]
