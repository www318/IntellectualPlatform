from __future__ import annotations

import io

from fastapi import HTTPException, UploadFile

from services.api.file_security import UploadRejected, inspect_upload

ALLOWED_TYPES = {"text/plain", "text/markdown", "application/pdf"}


def extract_pdf_pages(payload: bytes) -> list[str]:
    from pypdf import PdfReader

    return [page.extract_text() or "" for page in PdfReader(io.BytesIO(payload)).pages]


def pdf_page_spans(content: str, pages: list[str]) -> list[tuple[int, int, int]]:
    """Return source page intervals only when they match the stored text exactly."""
    joined = "\n\n".join(pages)
    if joined.strip() != content:
        return []
    leading = len(joined) - len(joined.lstrip())
    spans = []
    offset = 0
    for page_number, page in enumerate(pages, start=1):
        start = max(0, offset - leading)
        end = min(len(content), offset + len(page) - leading)
        if end > start:
            spans.append((start, end, page_number))
        offset += len(page) + 2
    return spans


async def extract_text(upload: UploadFile, max_bytes: int) -> tuple[str, int]:
    payload = await upload.read(max_bytes + 1)
    return extract_payload(upload.filename or "document", upload.content_type or "application/octet-stream", payload, max_bytes)


def extract_payload(filename: str, media_type: str, payload: bytes, max_bytes: int) -> tuple[str, int]:
    if not payload:
        raise HTTPException(400, "The uploaded file is empty")
    if len(payload) > max_bytes:
        raise HTTPException(413, f"File exceeds the {max_bytes // (1024 * 1024)} MB limit")
    suffix = filename.lower().rsplit(".", 1)[-1]
    if media_type not in ALLOWED_TYPES and suffix not in {"txt", "md", "pdf"}:
        raise HTTPException(415, "Supported file types are PDF, TXT, and Markdown")
    try:
        inspect_upload(payload, media_type, filename)
    except UploadRejected as error:
        raise HTTPException(422, str(error)) from error
    if media_type == "application/pdf" or suffix == "pdf":
        try:
            text = "\n\n".join(extract_pdf_pages(payload))
        except Exception as exc:
            raise HTTPException(422, f"Could not parse PDF: {exc}") from exc
    else:
        try:
            text = payload.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HTTPException(422, "Text documents must use UTF-8 encoding") from exc
    text = text.strip()
    if not text:
        raise HTTPException(422, "No searchable text was found in this document")
    return text, len(payload)
