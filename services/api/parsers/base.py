"""文档解析器抽象与路由。

原生解析（pypdf / UTF-8）永远可用；MinerU、Docling 通过 HTTP 接入，只有配置了
地址且文件类型受支持时才接管，失败默认回退原生解析。
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

logger = logging.getLogger("ipx.parsers")

PDF_TYPES = {"application/pdf"}
OFFICE_SUFFIXES = {"docx", "xlsx", "pptx"}


class ParseError(ValueError):
    """解析失败；由 API 层映射为 HTTP 422。"""


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    parser: str
    metadata: dict[str, Any] = field(default_factory=dict)


class DocumentParser(Protocol):
    name: str

    def supports(self, media_type: str, filename: str) -> bool: ...

    def parse(self, payload: bytes, filename: str) -> ParsedDocument: ...


def suffix_of(filename: str) -> str:
    return filename.lower().rsplit(".", 1)[-1] if "." in filename else ""


def is_pdf(media_type: str, filename: str) -> bool:
    return media_type in PDF_TYPES or suffix_of(filename) == "pdf"


def is_office(media_type: str, filename: str) -> bool:
    return suffix_of(filename) in OFFICE_SUFFIXES


class HttpDocumentParser:
    """外部解析服务的通用 HTTP 适配器。

    约定极简：POST ``{base_url}/parse``，multipart 字段名 ``file``；
    响应可以是 JSON（``text`` / ``markdown`` / ``md_content`` / ``content`` /
    ``result.text``）或纯文本。这样就可以在 MinerU / Docling 前放一层薄适配，
    而不必把它们的完整 API 固化进平台。
    """

    name = "http"

    def __init__(self, base_url: str, *, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def supports(self, media_type: str, filename: str) -> bool:
        return is_pdf(media_type, filename)

    def parse(self, payload: bytes, filename: str) -> ParsedDocument:
        try:
            response = httpx.post(
                f"{self.base_url}/parse",
                files={"file": (filename or "document", payload)},
                headers={"Accept": "application/json, text/plain"},
                timeout=self.timeout,
            )
            response.raise_for_status()
        except Exception as error:
            raise ParseError(f"{self.name} parser request failed: {error}") from error
        text = self._extract_text(response)
        if not text.strip():
            raise ParseError(f"{self.name} parser returned no text")
        return ParsedDocument(text=text.strip(), parser=self.name)

    def _extract_text(self, response: httpx.Response) -> str:
        content_type = response.headers.get("content-type", "")
        if "json" in content_type:
            try:
                data = response.json()
            except ValueError:
                return response.text
            if isinstance(data, dict):
                for key in ("text", "markdown", "md_content", "content"):
                    value = data.get(key)
                    if isinstance(value, str) and value.strip():
                        return value
                result = data.get("result")
                if isinstance(result, dict):
                    for key in ("text", "markdown", "md_content", "content"):
                        value = result.get(key)
                        if isinstance(value, str) and value.strip():
                            return value
                # 有些服务返回逐页/逐块数组。
                for key in ("pages", "blocks", "items"):
                    items = data.get(key)
                    if isinstance(items, list):
                        joined = "\n\n".join(
                            item.get("text") or item.get("markdown") or ""
                            for item in items
                            if isinstance(item, dict)
                        ).strip()
                        if joined:
                            return joined
            return ""
        return response.text


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def parser_mode() -> str:
    return os.getenv("IPX_PARSER_MODE", "auto").strip().lower() or "auto"


def _timeout() -> float:
    try:
        return float(os.getenv("IPX_PARSER_TIMEOUT", "60"))
    except ValueError:
        return 60.0


def configured_parsers() -> list[DocumentParser]:
    """按优先级返回已配置的外部解析器；未配置 URL 的不会出现。"""
    if parser_mode() == "native":
        return []
    from services.api.parsers.docling import DoclingParser
    from services.api.parsers.mineru import MinerUParser

    parsers: list[DocumentParser] = []
    mineru_url = os.getenv("IPX_PARSER_MINERU_URL", "").strip()
    if mineru_url:
        parsers.append(MinerUParser(mineru_url, timeout=_timeout()))
    docling_url = os.getenv("IPX_PARSER_DOCLING_URL", "").strip()
    if docling_url:
        parsers.append(DoclingParser(docling_url, timeout=_timeout()))
    return parsers


def parse_document(filename: str, media_type: str, payload: bytes) -> ParsedDocument:
    """按配置选择解析器，外部失败时按开关回退原生实现。"""
    from services.api.parsers.native import NativeParser

    native = NativeParser()
    fallback = _truthy(os.getenv("IPX_PARSER_FALLBACK", "true"))
    for parser in configured_parsers():
        if not parser.supports(media_type, filename):
            continue
        try:
            return parser.parse(payload, filename)
        except ParseError as error:
            if not fallback:
                raise
            logger.warning("%s parser failed; falling back to native: %s", parser.name, error)
            break
    return native.parse(payload, filename)


def active_parser(media_type: str, filename: str) -> str:
    """当前会接管该文件类型的解析器名，用于健康检查与日志。"""
    for parser in configured_parsers():
        if parser.supports(media_type, filename):
            return parser.name
    return "native"
