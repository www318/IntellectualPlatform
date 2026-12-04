"""browser_search：SearXNG 仍然是发现层，不交给 Moli 做关键词搜索。"""
from __future__ import annotations


async def browser_search(query: str, limit: int = 8) -> dict:
    from services.web_search.tools import web_search

    return await web_search(query, limit=limit)
