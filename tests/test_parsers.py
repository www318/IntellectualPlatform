"""文档解析路由：原生行为不变，外部解析器可接管且失败可回退。"""
from __future__ import annotations

import httpx
import pytest
from fastapi import HTTPException

from services.api.ingestion import extract_payload
from services.api.parsers import ParseError, ParsedDocument, parse_document
from services.api.parsers.docling import DoclingParser
from services.api.parsers.native import NativeParser

PDF_BYTES = b"%PDF-1.4\n% test payload\n"


def _response(url: str, *, json_body=None, text: str = "", status: int = 200):
    request = httpx.Request("POST", url)
    if json_body is not None:
        return httpx.Response(status, json=json_body, request=request)
    return httpx.Response(status, text=text, headers={"content-type": "text/plain"}, request=request)


def test_native_text_parsing_is_unchanged():
    text, size = extract_payload("notes.md", "text/markdown", "# 标题\n内容".encode(), 1024)
    assert text == "# 标题\n内容"
    assert size == len("# 标题\n内容".encode())


def test_external_parser_takes_over_when_configured(monkeypatch):
    monkeypatch.setenv("IPX_PARSER_MINERU_URL", "http://mineru:8000")
    monkeypatch.delenv("IPX_PARSER_DOCLING_URL", raising=False)
    seen: list[str] = []

    def fake_post(url, files=None, headers=None, timeout=None):
        seen.append(url)
        return _response(url, json_body={"markdown": "# MinerU 结果\n正文"})

    monkeypatch.setattr("services.api.parsers.base.httpx.post", fake_post)
    text, _ = extract_payload("policy.pdf", "application/pdf", PDF_BYTES, 1024)

    assert text == "# MinerU 结果\n正文"
    assert seen == ["http://mineru:8000/parse"]


def test_external_failure_falls_back_to_native(monkeypatch):
    monkeypatch.setenv("IPX_PARSER_MINERU_URL", "http://mineru:8000")
    monkeypatch.setenv("IPX_PARSER_FALLBACK", "true")

    def failing_post(url, files=None, headers=None, timeout=None):
        raise httpx.ConnectError("connection refused", request=httpx.Request("POST", url))

    monkeypatch.setattr("services.api.parsers.base.httpx.post", failing_post)
    monkeypatch.setattr(
        NativeParser, "parse",
        lambda self, payload, filename: ParsedDocument(text="native fallback", parser="native"),
    )

    assert parse_document("policy.pdf", "application/pdf", PDF_BYTES).text == "native fallback"


def test_external_failure_is_reported_when_fallback_is_disabled(monkeypatch):
    monkeypatch.setenv("IPX_PARSER_MINERU_URL", "http://mineru:8000")
    monkeypatch.setenv("IPX_PARSER_FALLBACK", "false")

    def failing_post(url, files=None, headers=None, timeout=None):
        return _response(url, status=503)

    monkeypatch.setattr("services.api.parsers.base.httpx.post", failing_post)
    with pytest.raises(ParseError, match="mineru parser request failed"):
        parse_document("policy.pdf", "application/pdf", PDF_BYTES)


def test_native_mode_ignores_configured_external_parser(monkeypatch):
    monkeypatch.setenv("IPX_PARSER_MINERU_URL", "http://mineru:8000")
    monkeypatch.setenv("IPX_PARSER_MODE", "native")

    def unexpected_post(*args, **kwargs):
        raise AssertionError("native 模式不应调用外部解析器")

    monkeypatch.setattr("services.api.parsers.base.httpx.post", unexpected_post)
    text, _ = extract_payload("notes.txt", "text/plain", "你好".encode(), 1024)
    assert text == "你好"


def test_docling_advertises_office_support():
    parser = DoclingParser("http://docling:5001")
    assert parser.supports("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "a.docx")
    assert parser.supports("application/pdf", "a.pdf")
    assert not parser.supports("text/plain", "a.txt")


def test_http_parser_accepts_nested_and_plain_text_responses(monkeypatch):
    monkeypatch.setenv("IPX_PARSER_MINERU_URL", "http://mineru:8000")

    def nested_post(url, files=None, headers=None, timeout=None):
        return _response(url, json_body={"result": {"text": "嵌套文本"}})

    monkeypatch.setattr("services.api.parsers.base.httpx.post", nested_post)
    assert parse_document("policy.pdf", "application/pdf", PDF_BYTES).text == "嵌套文本"

    def plain_post(url, files=None, headers=None, timeout=None):
        return _response(url, text="纯文本结果")

    monkeypatch.setattr("services.api.parsers.base.httpx.post", plain_post)
    assert parse_document("policy.pdf", "application/pdf", PDF_BYTES).text == "纯文本结果"


def test_missing_text_still_returns_http_422(monkeypatch):
    monkeypatch.delenv("IPX_PARSER_MINERU_URL", raising=False)
    monkeypatch.delenv("IPX_PARSER_DOCLING_URL", raising=False)
    with pytest.raises(HTTPException) as error:
        extract_payload("empty.txt", "text/plain", b"   ", 1024)
    assert error.value.status_code == 422
    assert "No searchable text" in error.value.detail


def test_declared_pdf_without_header_is_rejected_before_parsing(monkeypatch):
    monkeypatch.delenv("IPX_PARSER_MINERU_URL", raising=False)
    with pytest.raises(HTTPException) as error:
        extract_payload("fake.pdf", "application/pdf", b"not a pdf", 1024)
    assert error.value.status_code == 422
    assert "PDF header" in error.value.detail
