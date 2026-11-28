"""Uploads must be judged by content, not by their declared type."""
from __future__ import annotations

import pytest

from services.api import file_security


def _pdf() -> bytes:
    return b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF"


def test_pdf_passes_when_header_matches():
    assert file_security.inspect_upload(_pdf(), "application/pdf", "policy.pdf") == "pdf"


def test_text_upload_passes():
    assert file_security.inspect_upload("年假十五天".encode(), "text/plain", "a.txt") == "text"


def test_pdf_declared_but_not_pdf_is_rejected():
    with pytest.raises(file_security.UploadRejected, match="no PDF header"):
        file_security.assert_content_type(b"just text", "application/pdf", "policy.pdf")


def test_pdf_content_declared_as_text_is_rejected():
    with pytest.raises(file_security.UploadRejected, match="looks like a PDF"):
        file_security.assert_content_type(_pdf(), "text/plain", "policy.txt")


def test_executables_are_rejected():
    with pytest.raises(file_security.UploadRejected, match="executable"):
        file_security.assert_content_type(b"\x7fELF\x02\x01\x01", "text/plain", "a.txt")


def test_non_utf8_text_is_rejected():
    with pytest.raises(file_security.UploadRejected, match="UTF-8"):
        file_security.assert_content_type(b"\xff\xfe\x00bad", "text/plain", "a.txt")


def test_scanning_is_skipped_when_no_scanner_is_configured(monkeypatch):
    monkeypatch.delenv("IPX_CLAMAV_HOST", raising=False)
    monkeypatch.setenv("IPX_VIRUS_SCAN_MODE", "auto")
    called = []
    monkeypatch.setattr(file_security, "_clamav_scan", lambda *a, **k: called.append(1) or "stream: OK")
    file_security.scan_for_malware(b"data")
    assert called == []


def test_required_scanning_without_a_scanner_rejects_the_upload(monkeypatch):
    monkeypatch.delenv("IPX_CLAMAV_HOST", raising=False)
    monkeypatch.setenv("IPX_VIRUS_SCAN_MODE", "required")
    with pytest.raises(file_security.UploadRejected, match="no scanner is configured"):
        file_security.scan_for_malware(b"data")


def test_infected_payload_is_rejected(monkeypatch):
    monkeypatch.setenv("IPX_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("IPX_VIRUS_SCAN_MODE", "auto")
    monkeypatch.setattr(file_security, "_clamav_scan", lambda *a, **k: "stream: Eicar-Test-Signature FOUND")
    with pytest.raises(file_security.UploadRejected, match="malware scanner"):
        file_security.scan_for_malware(b"x")


def test_clean_payload_passes(monkeypatch):
    monkeypatch.setenv("IPX_CLAMAV_HOST", "clamav")
    monkeypatch.setattr(file_security, "_clamav_scan", lambda *a, **k: "stream: OK")
    file_security.scan_for_malware(b"x")


def test_scanner_outage_does_not_block_uploads_in_auto_mode(monkeypatch):
    monkeypatch.setenv("IPX_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("IPX_VIRUS_SCAN_MODE", "auto")

    def unreachable(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(file_security, "_clamav_scan", unreachable)
    file_security.scan_for_malware(b"x")  # must not raise


def test_scanner_outage_blocks_uploads_when_required(monkeypatch):
    monkeypatch.setenv("IPX_CLAMAV_HOST", "clamav")
    monkeypatch.setenv("IPX_VIRUS_SCAN_MODE", "required")

    def unreachable(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(file_security, "_clamav_scan", unreachable)
    with pytest.raises(file_security.UploadRejected, match="unavailable"):
        file_security.scan_for_malware(b"x")
