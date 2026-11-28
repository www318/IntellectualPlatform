"""Docling 解析器适配。

Docling 能处理 Office 文档；上传白名单目前只放开 PDF/TXT/Markdown，
但 ``supports`` 已为后续扩展留出入口。
"""
from __future__ import annotations

from services.api.parsers.base import HttpDocumentParser, is_office, is_pdf


class DoclingParser(HttpDocumentParser):
    name = "docling"

    def supports(self, media_type: str, filename: str) -> bool:
        return is_pdf(media_type, filename) or is_office(media_type, filename)
