"""文本层表格识别。

针对「文本层保留了列间距」的 PDF：把连续、列数稳定的多空格行识别为表格，
并保留行列结构。扫描件与合并单元格不在本模块范围内（由外部解析器或后续
OCR/视觉模型处理）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from packages.document_intelligence.ir import BBox
from packages.document_intelligence.pdf.text_layer import PageText, TextLine

PIPE_ROW = re.compile(r"^\|.*\|$")
MULTI_SPACE = re.compile(r"\s{2,}")


@dataclass
class TableRegion:
    rows: list[list[str]]
    bbox: BBox
    line_indexes: tuple[int, ...]


def split_cells(text: str) -> list[str]:
    stripped = text.strip()
    if PIPE_ROW.match(stripped):
        return [cell.strip() for cell in stripped.strip("|").split("|")]
    return [cell for cell in (part.strip() for part in MULTI_SPACE.split(stripped)) if cell]


def _looks_numeric(cell: str) -> bool:
    return bool(re.fullmatch(r"[-+]?[\d,.]+\s*(%|元|万|台|天|年|月|日)?", cell))


def _valid_region(rows: list[list[str]]) -> bool:
    if len(rows) < 2:
        return False
    width = max(len(row) for row in rows)
    if width < 3:
        return False
    cells = [cell for row in rows for cell in row if cell]
    if len(cells) < len(rows) * 2:
        return False
    if sum(1 for cell in cells if len(cell) > 60) / len(cells) > 0.2:
        return False
    if sum(1 for cell in cells if "...." in cell) / len(cells) > 0.3:
        return False
    # 至少有一个数值列或首行像表头，避免把普通多空格文本当成表格。
    has_number = any(_looks_numeric(cell) for row in rows[1:] for cell in row[1:])
    header_like = len(rows[0]) >= 3 and all(len(cell) <= 20 for cell in rows[0])
    return has_number or header_like


def _row_width(rows: list[list[str]]) -> int:
    return max(len(row) for row in rows)


def detect_tables(page: PageText) -> list[TableRegion]:
    """按阅读顺序扫描行，返回互不重叠的表格区域。"""
    lines = sorted(enumerate(page.lines), key=lambda item: (item[1].bbox.y0, item[1].bbox.x0))
    regions: list[TableRegion] = []
    current: list[tuple[int, TextLine, list[str]]] = []

    def flush() -> None:
        if not current:
            return
        width = max(len(cells) for _, _, cells in current)
        if _valid_region([cells for _, _, cells in current]):
            rows = [_pad(cells, width) for _, _, cells in current]
            bbox = current[0][1].bbox
            for _, line, _ in current[1:]:
                bbox = bbox.union(line.bbox)
            regions.append(TableRegion(rows, bbox, tuple(index for index, _, _ in current)))
        current.clear()

    for index, line in lines:
        cells = split_cells(line.text)
        if len(cells) < 3:
            flush()
            continue
        if current:
            previous = current[-1][1]
            gap = line.bbox.y0 - previous.bbox.y1
            if gap > max(0.012, 2.2 * previous.bbox.height) or abs(len(cells) - _row_width([c for _, _, c in current])) > 1:
                flush()
        current.append((index, line, cells))
    flush()
    return regions


def _pad(cells: list[str], width: int) -> list[str]:
    return cells + [""] * (width - len(cells))
