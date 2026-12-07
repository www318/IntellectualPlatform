"""交付物内容校验：媒体类型必须与真实字节一致。

只相信客户端声明的 ``Content-Type`` 会让 ``.exe`` 伪装成 PDF 进入下载链接，
所以发布前按文件头（magic bytes）校验一次。这里不做病毒扫描——那是
``IPX_VIRUS_SCAN_MODE`` 的职责，两者互补。
"""
from __future__ import annotations

import io
import json
import zipfile

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ZIP_OOXML = "application/zip"
HTML = "text/html"
MARKDOWN = "text/markdown"
PLAIN = "text/plain"
CSV = "text/csv"
JSON = "application/json"
# BRT-08：浏览器证据截图。图片进入清单必须同样过文件头校验，
# 防止伪装扩展名的可执行文件借证据通道下发。
PNG = "image/png"
JPEG = "image/jpeg"

SUPPORTED = (PDF, DOCX, XLSX, PPTX, HTML, MARKDOWN, PLAIN, CSV, JSON, PNG, JPEG)

_EXTENSIONS = {
    ".pdf": PDF,
    ".docx": DOCX,
    ".xlsx": XLSX,
    ".pptx": PPTX,
    ".html": HTML,
    ".htm": HTML,
    ".md": MARKDOWN,
    ".markdown": MARKDOWN,
    ".txt": PLAIN,
    ".csv": CSV,
    ".json": JSON,
    ".png": PNG,
    ".jpg": JPEG,
    ".jpeg": JPEG,
}

_OOXML_PREFIX = {DOCX: "word/", XLSX: "xl/", PPTX: "ppt/"}


class ArtifactRejected(RuntimeError):
    """内容与声明的媒体类型不符，或类型不受支持。"""


def normalize_media_type(value: str) -> str:
    return (value or "").split(";")[0].strip().lower()


def media_type_for_filename(filename: str, fallback: str = "") -> str:
    lowered = (filename or "").lower()
    for suffix, media_type in _EXTENSIONS.items():
        if lowered.endswith(suffix):
            return media_type
    return normalize_media_type(fallback) or "application/octet-stream"


def _text(payload: bytes) -> str:
    if b"\x00" in payload:
        raise ArtifactRejected("text artifacts must not contain binary NUL bytes")
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ArtifactRejected("text artifacts must be valid UTF-8") from error


def validate(media_type: str, payload: bytes) -> None:
    """校验失败抛 :class:`ArtifactRejected`，成功则静默返回。"""
    if not payload:
        raise ArtifactRejected("artifact content is empty")
    if media_type == PDF:
        if not payload.startswith(b"%PDF-"):
            raise ArtifactRejected("content is not a PDF document")
        return
    if media_type in _OOXML_PREFIX:
        prefix = _OOXML_PREFIX[media_type]
        if not payload.startswith(b"PK\x03\x04"):
            raise ArtifactRejected("content is not an OOXML package")
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as package:
                names = package.namelist()
        except zipfile.BadZipFile as error:
            raise ArtifactRejected("OOXML package is corrupt") from error
        if not any(name.startswith(prefix) for name in names):
            raise ArtifactRejected(f"OOXML package does not contain {prefix}")
        return
    if media_type == HTML:
        text = _text(payload)
        if not text.lstrip().startswith("<"):
            raise ArtifactRejected("content is not HTML")
        return
    if media_type == JSON:
        try:
            json.loads(_text(payload))
        except json.JSONDecodeError as error:
            raise ArtifactRejected("content is not valid JSON") from error
        return
    if media_type in (MARKDOWN, PLAIN, CSV):
        _text(payload)
        return
    if media_type == PNG:
        if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ArtifactRejected("content is not a PNG image")
        return
    if media_type == JPEG:
        if not payload.startswith(b"\xff\xd8\xff"):
            raise ArtifactRejected("content is not a JPEG image")
        if not payload.endswith(b"\xff\xd9"):
            raise ArtifactRejected("JPEG image is truncated")
        return
    raise ArtifactRejected(f"unsupported artifact media type: {media_type or 'unknown'}")
