"""网页抓取结果 → documents.metadata。

沿用 ``knowledge.py::ingest_url`` 的 ``metadata.source`` 约定，并补充来源哈希、
抓取时间与提取器版本，供版本去重和引用展示使用。
"""
from __future__ import annotations

from typing import Any

from packages.browser_contract.schemas import BrowserFetchResult


def normalize(
    result: BrowserFetchResult, *, imported_from: str = "moli_web_connector",
) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "title": result.title or result.requested_url,
        "source_url": result.requested_url,
        "canonical_url": result.final_url,
        "fetched_at": result.fetched_at.isoformat(),
        "content_hash": result.content_hash,
        "extractor": result.extraction_method.split(".")[0] or "moli",
        "extractor_version": result.browser_version,
        "imported_from": imported_from,
        "source": {
            "type": "url",
            "url": result.requested_url,
            "canonical_url": result.final_url,
            "fetched_at": result.fetched_at.isoformat(),
            "content_hash": result.content_hash,
            "extractor": result.extraction_method,
            "extractor_version": result.browser_version,
        },
    }
    return metadata
