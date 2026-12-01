"""Shared lexical term extraction for deterministic matching.

Extracted from ``services/agent_runtime/skills.py::_keywords`` unchanged so that
skill selection and guidance retrieval score against the same tokens. No
tokenizer dependency, no model call: the same text always yields the same set.
"""
from __future__ import annotations

import re

_CJK_RUN = re.compile(r"[一-鿿]+")
_LATIN_WORD = re.compile(r"[a-z0-9]{2,}")
#: Characters that carry no topic signal on their own.
_STOP_CHARS = set("的了是在和与及或有无也就都还很更最一这个那什么怎如何请问吗呢啊把被让")


def terms(text: str) -> set[str]:
    """CJK bigrams plus latin words.

    Single CJK characters are far too noisy: "怎么部署这个服务" would otherwise
    match "个贷" through the shared character "个". Bigrams keep matching
    explainable without pulling in a tokenizer dependency.
    """
    lowered = (text or "").lower()
    words = set(_LATIN_WORD.findall(lowered))
    for run in _CJK_RUN.findall(lowered):
        if len(run) == 1:
            if run not in _STOP_CHARS:
                words.add(run)
            continue
        for index in range(len(run) - 1):
            pair = run[index:index + 2]
            if pair[0] not in _STOP_CHARS or pair[1] not in _STOP_CHARS:
                words.add(pair)
    return words
