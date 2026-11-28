"""Upload hardening: content sniffing and optional malware scanning.

The declared media type comes from the browser and cannot be trusted — a file
named ``.pdf`` may be anything. Two independent checks run before a byte is
parsed:

1. **magic-number sniffing** — a PDF must start with ``%PDF-``; a text upload
   must actually decode as UTF-8 and must not be a PDF/executable in disguise;
2. **malware scanning** — when ``IPX_CLAMAV_HOST`` is set the payload is
   streamed to ClamAV over its INSTREAM protocol. ``IPX_VIRUS_SCAN_MODE``
   controls the policy:

   * ``auto`` (default) — scan when ClamAV is configured, otherwise skip;
   * ``required`` — refuse the upload when ClamAV is not configured or is down;
   * ``off`` — never scan.
"""
from __future__ import annotations

import logging
import os
import socket
import struct

logger = logging.getLogger("ipx.file_security")

PDF_MAGIC = b"%PDF-"
#: Executable/container signatures that must never reach the parser.
BLOCKED_MAGIC = (
    b"MZ",              # PE / DOS executable
    b"\x7fELF",         # ELF
    b"\xca\xfe\xba\xbe",  # Mach-O fat / Java class
    b"\xcf\xfa\xed\xfe",  # Mach-O 64
)
SNIFF_BYTES = 8
MAX_SCAN_BYTES = 32 * 1024 * 1024


class UploadRejected(ValueError):
    """The payload failed a security check."""


def scan_mode() -> str:
    return (os.getenv("IPX_VIRUS_SCAN_MODE", "auto").strip().lower() or "auto")


def clamav_endpoint() -> tuple[str, int]:
    host = os.getenv("IPX_CLAMAV_HOST", "").strip()
    port = int(os.getenv("IPX_CLAMAV_PORT", "3310") or 3310)
    return host, port


def sniff(payload: bytes) -> str:
    """Classify by magic number, never by filename."""
    head = payload[:SNIFF_BYTES]
    if head.startswith(PDF_MAGIC):
        return "pdf"
    if head.startswith(BLOCKED_MAGIC):
        return "binary"
    return "text"


def assert_content_type(payload: bytes, media_type: str, filename: str) -> str:
    """Reject uploads whose bytes contradict their declared type."""
    kind = sniff(payload)
    suffix = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    declared_pdf = media_type == "application/pdf" or suffix == "pdf"

    if kind == "binary":
        raise UploadRejected("The uploaded file is an executable or binary container")
    if declared_pdf and kind != "pdf":
        raise UploadRejected("The file is declared as PDF but has no PDF header")
    if not declared_pdf and kind == "pdf":
        raise UploadRejected("The file looks like a PDF but is declared as another type")
    if not declared_pdf:
        try:
            payload.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise UploadRejected("Text documents must use UTF-8 encoding") from error
    return kind


def _clamav_scan(payload: bytes, host: str, port: int, timeout: float = 10.0) -> str:
    """Stream the payload through ClamAV INSTREAM and return its verdict line."""
    with socket.create_connection((host, port), timeout=timeout) as connection:
        connection.settimeout(timeout)
        connection.sendall(b"zINSTREAM\0")
        for start in range(0, len(payload), 8192):
            chunk = payload[start:start + 8192]
            connection.sendall(struct.pack("!I", len(chunk)) + chunk)
        connection.sendall(struct.pack("!I", 0))
        response = connection.recv(4096).decode("utf-8", "replace").strip()
    return response


def scan_for_malware(payload: bytes) -> None:
    """Raise when ClamAV reports a signature or the policy demands a scanner."""
    mode = scan_mode()
    if mode == "off":
        return
    host, port = clamav_endpoint()
    if not host:
        if mode == "required":
            raise UploadRejected("Virus scanning is required but no scanner is configured")
        return
    if len(payload) > MAX_SCAN_BYTES:
        raise UploadRejected("The uploaded file is too large to be scanned")
    try:
        verdict = _clamav_scan(payload, host, port)
    except OSError as error:
        logger.warning("malware scanner unreachable at %s:%s: %s", host, port, error)
        if mode == "required":
            raise UploadRejected("Virus scanning is unavailable") from error
        return
    if "FOUND" in verdict:
        logger.error("malware signature detected: %s", verdict)
        raise UploadRejected(f"The uploaded file was rejected by the malware scanner: {verdict}")
    if verdict and "OK" not in verdict:
        logger.warning("unexpected scanner verdict: %s", verdict)


def inspect_upload(payload: bytes, media_type: str, filename: str) -> str:
    """Full pre-parse inspection. Returns the sniffed kind."""
    scan_for_malware(payload)
    return assert_content_type(payload, media_type, filename)
