"""版面分析：标题识别、段落合并、页眉页脚与 XY-cut 阅读顺序。

算法思路来自 MinerU/Docling 的版面阶段（标题分型、阅读顺序恢复），实现与阈值
为 IPX 自研，不复制上游代码。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from packages.document_intelligence.ir import BBox, Element, ElementType
from packages.document_intelligence.pdf.text_layer import PageText, TextLine
from packages.document_intelligence.tables import detect_tables

CHAPTER = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]+\s*章")
SECTION = re.compile(r"^第\s*[一二三四五六七八九十百零〇\d]+\s*节")
CN_ITEM = re.compile(r"^[一二三四五六七八九十]+\s*、")
NUM_HEADING = re.compile(r"^(\d+(?:\.\d+){0,3})\s*[、.．]?\s*")
PAGE_NUMBER = re.compile(r"^(第\s*\d+\s*页|\d{1,4}\s*(/\s*\d{1,4})?)$")
SENTENCE_END = ("。", "！", "？", "；", ".", "!", "?", ";")
CJK = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class _Block:
    lines: list[TextLine]
    type: ElementType = ElementType.PARAGRAPH
    level: int | None = None

    @property
    def bbox(self) -> BBox:
        bbox = self.lines[0].bbox
        for line in self.lines[1:]:
            bbox = bbox.union(line.bbox)
        return bbox

    @property
    def text(self) -> str:
        result = ""
        for line in self.lines:
            result = _join(result, line.text)
        return result


def _join(left: str, right: str) -> str:
    if not left:
        return right
    if left.endswith("-") and right[:1].islower():
        return left[:-1] + right
    if CJK.match(left[-1]) or CJK.match(right[0]):
        return left + right
    return f"{left} {right}"


def _body_size(lines: list[TextLine]) -> float:
    weights: dict[float, int] = {}
    for line in lines:
        key = round(line.font_size * 2) / 2
        weights[key] = weights.get(key, 0) + len(line.text)
    return max(weights, key=weights.get) if weights else 10.0


def _heading_level(line: TextLine, body_size: float) -> int | None:
    text = line.text.strip()
    if not text or len(text) > 80 or text.endswith(SENTENCE_END):
        return None
    if CHAPTER.match(text):
        return 1
    if SECTION.match(text):
        return 2
    if CN_ITEM.match(text):
        return 2
    match = NUM_HEADING.match(text)
    if match:
        depth = match.group(1).count(".") + 1
        remainder = text[match.end():].strip()
        if remainder and len(remainder) <= 50:
            return min(6, depth + 1)
    ratio = line.font_size / body_size if body_size else 1.0
    if ratio >= 1.5 and len(text) <= 50:
        return 1
    if ratio >= 1.25 and len(text) <= 60:
        return 2
    if ratio >= 1.12 and len(text) <= 60:
        return 3
    return None


def _margin_type(line: TextLine, body_size: float) -> ElementType | None:
    bbox = line.bbox
    in_top = bbox.y1 <= 0.06
    in_bottom = bbox.y0 >= 0.94
    if not (in_top or in_bottom):
        return None
    if PAGE_NUMBER.match(line.text.strip()):
        return ElementType.PAGE_NUMBER
    if line.font_size < body_size * 0.95 or len(line.text) <= 40:
        return ElementType.HEADER if in_top else ElementType.FOOTER
    return None


def _should_break(previous: TextLine, current: TextLine) -> bool:
    if abs(current.font_size - previous.font_size) / max(previous.font_size, 1.0) > 0.2:
        return True
    # 不同栏之间即使同一水平线也必须断开，否则会把右栏并进左栏。
    if current.bbox.x0 > previous.bbox.x1 + 0.02 or previous.bbox.x0 > current.bbox.x1 + 0.02:
        return True
    gap = current.bbox.y0 - previous.bbox.y1
    if gap > max(0.015, 1.3 * previous.bbox.height):
        return True
    indent_current = current.bbox.x0 - previous.bbox.x0
    return indent_current > 0.02


def _blocks(page: PageText, lines: list[TextLine], body_size: float, first_page: bool) -> list[Element]:
    elements: list[Element] = []
    current: list[TextLine] = []

    def flush() -> None:
        if not current:
            return
        text = ""
        for line in current:
            text = _join(text, line.text)
        bbox = current[0].bbox
        for line in current[1:]:
            bbox = bbox.union(line.bbox)
        elements.append(Element(ElementType.PARAGRAPH, page.number, bbox=bbox, text=text))
        current.clear()

    for line in sorted(lines, key=lambda item: (item.bbox.y0, item.bbox.x0)):
        margin = _margin_type(line, body_size)
        if margin is not None:
            flush()
            elements.append(Element(margin, page.number, bbox=line.bbox, text=line.text))
            continue
        level = _heading_level(line, body_size)
        if level is not None:
            flush()
            heading_type = ElementType.HEADING
            if first_page and level == 1 and line.bbox.y0 < 0.4 and line.font_size >= body_size * 1.5:
                heading_type = ElementType.DOC_TITLE
            elements.append(Element(heading_type, page.number, bbox=line.bbox, text=line.text, level=level))
            continue
        if current and _should_break(current[-1], line):
            flush()
        current.append(line)
    flush()
    return elements


def _gaps(intervals: list[tuple[float, float]], minimum: float) -> list[tuple[float, float]]:
    if not intervals:
        return []
    merged: list[list[float]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [
        (merged[index][1], merged[index + 1][0])
        for index in range(len(merged) - 1)
        if merged[index + 1][0] - merged[index][1] >= minimum
    ]


def _xy_cut(elements: list[Element], depth: int = 0) -> list[Element]:
    """递归 XY-cut：先列后行；全宽元素会阻止错误的分列。"""
    if len(elements) <= 1 or depth >= 8:
        return sorted(elements, key=lambda item: ((item.bbox.y0 if item.bbox else 0), (item.bbox.x0 if item.bbox else 0)))
    boxes = [item for item in elements if item.bbox is not None]
    if len(boxes) != len(elements):
        return elements

    x_gaps = _gaps([(item.bbox.x0, item.bbox.x1) for item in boxes], 0.035)
    for start, end in sorted(x_gaps, key=lambda gap: gap[1] - gap[0], reverse=True):
        left = [item for item in boxes if item.bbox.x1 <= start + 1e-6]
        right = [item for item in boxes if item.bbox.x0 >= end - 1e-6]
        if left and right and len(left) + len(right) == len(boxes):
            return _xy_cut(left, depth + 1) + _xy_cut(right, depth + 1)

    y_gaps = _gaps([(item.bbox.y0, item.bbox.y1) for item in boxes], 0.008)
    for start, end in sorted(y_gaps, key=lambda gap: gap[1] - gap[0], reverse=True):
        top = [item for item in boxes if item.bbox.y1 <= start + 1e-6]
        bottom = [item for item in boxes if item.bbox.y0 >= end - 1e-6]
        if top and bottom and len(top) + len(bottom) == len(boxes):
            return _xy_cut(top, depth + 1) + _xy_cut(bottom, depth + 1)

    return sorted(boxes, key=lambda item: ((item.bbox.y0), (item.bbox.x0)))


def analyze_page(page: PageText) -> list[Element]:
    """把一页文本行转换为带阅读顺序的元素。"""
    tables = detect_tables(page)
    consumed = {index for table in tables for index in table.line_indexes}
    remaining = [line for index, line in enumerate(page.lines) if index not in consumed]
    body_size = _body_size(remaining or page.lines)
    elements = _blocks(page, remaining, body_size, first_page=page.number == 1)
    for table in tables:
        elements.append(Element(ElementType.TABLE, page.number, bbox=table.bbox, rows=table.rows))

    ordered = _xy_cut(elements)
    for order, element in enumerate(ordered, start=1):
        element.order = order
    return ordered
