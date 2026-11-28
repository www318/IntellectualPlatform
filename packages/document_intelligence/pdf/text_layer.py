"""PDF 文本层提取。

只依赖 pypdf：把每个文本片段按基线聚成行，保留字号、字体名与归一化坐标。
扫描件（没有文本层）会得到空行列表，由上层决定是否走 OCR。
"""
from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass

from packages.document_intelligence.ir import BBox

logger = logging.getLogger("ipx.document_intelligence.pdf")


class DocumentAnalysisError(RuntimeError):
    """PDF 结构损坏或文本层不可读。"""


@dataclass(frozen=True)
class TextLine:
    text: str
    bbox: BBox
    font_size: float
    font_name: str = ""
    bold: bool = False


@dataclass
class PageText:
    number: int
    width: float
    height: float
    lines: list[TextLine]

    @property
    def empty(self) -> bool:
        return not any(line.text.strip() for line in self.lines)


@dataclass
class _Fragment:
    text: str
    x: float
    y: float
    size: float
    font_name: str


_CJK = re.compile(r"[\u4e00-\u9fff]")


def _join_fragments(left: str, right: str) -> str:
    """中文片段之间不加空格，拉丁片段之间保留一个空格。"""
    if not left:
        return right
    if not right:
        return left
    if _CJK.match(left[-1]) or _CJK.match(right[0]):
        return left + right
    return f"{left} {right}"


def _normalize(x0: float, y0: float, x1: float, y1: float, width: float, height: float) -> BBox:
    if width <= 0 or height <= 0:
        raise DocumentAnalysisError("PDF page has no valid media box")
    left = min(max(x0 / width, 0.0), 1.0)
    right = min(max(x1 / width, 0.0), 1.0)
    top = min(max(1.0 - y1 / height, 0.0), 1.0)
    bottom = min(max(1.0 - y0 / height, 0.0), 1.0)
    if right <= left:
        right = min(1.0, left + 1e-4)
    if bottom <= top:
        bottom = min(1.0, top + 1e-4)
    return BBox(left, top, right, bottom)


def _text_width(text: str, size: float) -> float:
    """粗略字宽：中文按全角、拉丁按半角；只用于版面聚类，不参与最终引用。"""
    return sum(size if _CJK.match(char) else size * 0.52 for char in text)


def _group_lines(fragments: list[_Fragment], width: float, height: float) -> list[TextLine]:
    fragments = sorted(fragments, key=lambda item: (-item.y, item.x))
    grouped: list[list[_Fragment]] = []
    for fragment in fragments:
        if grouped:
            current = grouped[-1]
            anchor = current[0]
            tolerance = max(1.2, 0.35 * min(anchor.size, fragment.size))
            if abs(fragment.y - anchor.y) <= tolerance:
                current.append(fragment)
                continue
        grouped.append([fragment])

    lines: list[TextLine] = []
    for group in grouped:
        group.sort(key=lambda item: item.x)
        text = ""
        for fragment in group:
            text = _join_fragments(text, fragment.text)
        if not text.strip():
            continue
        x0 = min(item.x for item in group)
        x1 = max(item.x + _text_width(item.text, item.size) for item in group)
        size = max(item.size for item in group)
        y = min(item.y for item in group)
        bbox = _normalize(x0, y, x1, y + size, width, height)
        font_name = group[0].font_name
        lines.append(
            TextLine(
                text=text.strip(),
                bbox=bbox,
                font_size=round(size, 2),
                font_name=font_name,
                bold="bold" in font_name.casefold(),
            )
        )
    return lines


def extract_text_layer(payload: bytes) -> list[PageText]:
    """逐页提取文本行；任何解析异常都转成 ``DocumentAnalysisError``。"""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(payload))
    except Exception as error:
        raise DocumentAnalysisError(f"could not open PDF: {error}") from error

    pages: list[PageText] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
        except Exception as error:
            raise DocumentAnalysisError(f"page {index}: invalid media box") from error
        fragments: list[_Fragment] = []

        def visitor(text, cm, tm, font_dict, font_size):
            # 保留行内多空格：文本层表格依赖列间距，不能压缩成单空格。
            cleaned = (text or "").replace("\r", " ").replace("\n", " ").strip()
            if not cleaned:
                return
            try:
                x = float(tm[4])
                y = float(tm[5])
            except (TypeError, IndexError, ValueError):
                return
            try:
                size = abs(float(font_size or 0)) or 10.0
            except (TypeError, ValueError):
                size = 10.0
            name = ""
            if isinstance(font_dict, dict):
                name = str(font_dict.get("/BaseFont") or font_dict.get("BaseFont") or "")
            fragments.append(_Fragment(cleaned, x, y, size, name))

        try:
            page.extract_text(visitor_text=visitor)
        except Exception as error:
            raise DocumentAnalysisError(f"page {index}: could not extract text layer: {error}") from error
        pages.append(PageText(index, width, height, _group_lines(fragments, width, height)))
    return pages
