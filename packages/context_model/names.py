"""实体名称规范化：Context Engine 与知识图谱共用的唯一实现。"""
from __future__ import annotations

import re
import unicodedata

#: 自动别名发现的最小名字长度，单字实体太容易误配。
MIN_ALIAS_LENGTH = 2

_SEPARATORS = re.compile(r"[\s\-·・.。,，、_]+")


def normalize_name(name: str) -> str:
    """NFKC 折叠全半角/兼容字符，去空白与常见连接符，casefold。"""
    text = unicodedata.normalize("NFKC", (name or "")).casefold()
    return _SEPARATORS.sub("", text).strip()
