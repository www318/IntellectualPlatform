"""文档解析路由。"""
from __future__ import annotations

from services.api.parsers.base import (
    DocumentParser,
    HttpDocumentParser,
    ParsedDocument,
    ParseError,
    active_parser,
    configured_parsers,
    parse_document,
    parser_mode,
)

__all__ = [
    "DocumentParser",
    "HttpDocumentParser",
    "ParseError",
    "ParsedDocument",
    "active_parser",
    "configured_parsers",
    "parse_document",
    "parser_mode",
]
