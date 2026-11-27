from __future__ import annotations

import io

from fastapi import HTTPException, UploadFile

ALLOWED_TYPES = {"text/plain", "text/markdown", "application/pdf"}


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
    if media_type == "application/pdf" or suffix == "pdf":
        try:
            from pypdf import PdfReader

            pages = PdfReader(io.BytesIO(payload)).pages
            text = "\n\n".join(page.extract_text() or "" for page in pages)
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
