"""原生解析：UTF-8 文本与可提取文本的 PDF。

保持接入外部解析器之前的行为与错误文案，确保 API 契约不变。
"""
from __future__ import annotations

from services.api.parsers.base import ParseError, ParsedDocument, is_pdf


class NativeParser:
    name = "native"

    def supports(self, media_type: str, filename: str) -> bool:
        return True

    def parse(self, payload: bytes, filename: str) -> ParsedDocument:
        if is_pdf("", filename):
            from services.api.ingestion import extract_pdf_pages

            try:
                text = "\n\n".join(extract_pdf_pages(payload))
            except Exception as error:
                raise ParseError(f"Could not parse PDF: {error}") from error
        else:
            try:
                text = payload.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise ParseError("Text documents must use UTF-8 encoding") from error
        text = text.strip()
        if not text:
            raise ParseError("No searchable text was found in this document")
        return ParsedDocument(text=text, parser=self.name)
