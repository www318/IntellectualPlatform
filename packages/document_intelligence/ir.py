"""IPX 文档中间表示（Document IR）。

所有解析器（原生文本层、OCR、外部 MinerU/Docling）最终都收敛到这一层：
页面 → 元素（标题/段落/表格/图片/公式…），元素携带归一化坐标与阅读顺序。
分块、嵌入、引用和评测只依赖 IR，不再依赖某个具体解析器的输出格式。

坐标约定与 MinerU 一致：左上角原点、0~1 归一化、bbox 为 (x0, y0, x1, y1)。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterator


class ElementType(str, Enum):
    DOC_TITLE = "doc_title"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    TABLE = "table"
    FIGURE = "figure"
    FORMULA = "formula"
    CAPTION = "caption"
    FOOTNOTE = "footnote"
    HEADER = "header"
    FOOTER = "footer"
    PAGE_NUMBER = "page_number"
    CODE = "code"
    REFERENCE = "reference"
    UNKNOWN = "unknown"

    @property
    def textual(self) -> bool:
        return self not in {
            ElementType.FIGURE,
            ElementType.TABLE,
            ElementType.HEADER,
            ElementType.FOOTER,
            ElementType.PAGE_NUMBER,
        }


@dataclass(frozen=True)
class BBox:
    """归一化矩形，左上角原点。"""

    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        values = (self.x0, self.y0, self.x1, self.y1)
        if any(not 0.0 <= value <= 1.0 for value in values):
            raise ValueError(f"bbox must be normalized to 0..1, got {values}")
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError(f"bbox must have positive area, got {values}")

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2

    def union(self, other: "BBox") -> "BBox":
        return BBox(
            min(self.x0, other.x0), min(self.y0, other.y0),
            max(self.x1, other.x1), max(self.y1, other.y1),
        )

    def horizontal_overlap(self, other: "BBox") -> float:
        return max(0.0, min(self.x1, other.x1) - max(self.x0, other.x0))

    def vertical_overlap(self, other: "BBox") -> float:
        return max(0.0, min(self.y1, other.y1) - max(self.y0, other.y0))

    def to_list(self) -> list[float]:
        return [self.x0, self.y0, self.x1, self.y1]


@dataclass
class Element:
    type: ElementType
    page: int
    order: int = 0
    bbox: BBox | None = None
    text: str = ""
    level: int | None = None
    rows: list[list[str]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.text = (self.text or "").strip()
        if self.level is not None and not 1 <= self.level <= 6:
            raise ValueError(f"heading level must be 1..6, got {self.level}")
        if self.type is ElementType.TABLE and not self.rows and self.text:
            self.rows = parse_markdown_rows(self.text)

    @property
    def textual(self) -> bool:
        return self.type.textual

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "type": self.type.value,
            "page": self.page,
            "order": self.order,
            "text": self.text,
            "level": self.level,
            "rows": self.rows,
            "metadata": self.metadata,
        }
        if self.bbox is not None:
            payload["bbox"] = self.bbox.to_list()
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Element":
        bbox = payload.get("bbox")
        return cls(
            type=ElementType(payload.get("type", "unknown")),
            page=int(payload.get("page", 1)),
            order=int(payload.get("order", 0)),
            bbox=BBox(*(float(value) for value in bbox)) if bbox else None,
            text=payload.get("text") or "",
            level=payload.get("level"),
            rows=[list(row) for row in payload.get("rows") or []],
            metadata=dict(payload.get("metadata") or {}),
        )


@dataclass
class Page:
    number: int
    width: float = 0.0
    height: float = 0.0
    elements: list[Element] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "width": self.width,
            "height": self.height,
            "elements": [element.to_dict() for element in self.elements],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Page":
        return cls(
            number=int(payload.get("number", 1)),
            width=float(payload.get("width", 0)),
            height=float(payload.get("height", 0)),
            elements=[Element.from_dict(item) for item in payload.get("elements") or []],
        )


@dataclass
class Document:
    document_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    source: str = ""
    pages: list[Page] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def elements(self, *, include_marginals: bool = False) -> Iterator[Element]:
        for page in sorted(self.pages, key=lambda item: item.number):
            for element in sorted(page.elements, key=lambda item: item.order):
                if not include_marginals and element.type in {
                    ElementType.HEADER, ElementType.FOOTER, ElementType.PAGE_NUMBER,
                }:
                    continue
                yield element

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "source": self.source,
            "metadata": self.metadata,
            "pages": [page.to_dict() for page in self.pages],
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Document":
        return cls(
            document_id=str(payload.get("document_id") or uuid.uuid4()),
            source=str(payload.get("source") or ""),
            pages=[Page.from_dict(item) for item in payload.get("pages") or []],
            metadata=dict(payload.get("metadata") or {}),
        )

    def validate(self) -> list[str]:
        """返回结构问题列表；空列表表示 IR 可安全进入分块阶段。"""
        problems: list[str] = []
        numbers = [page.number for page in self.pages]
        if len(numbers) != len(set(numbers)):
            problems.append("page numbers must be unique")
        for page in self.pages:
            orders = [element.order for element in page.elements]
            if len(orders) != len(set(orders)):
                problems.append(f"page {page.number}: element order must be unique")
            for element in page.elements:
                if element.page != page.number:
                    problems.append(f"page {page.number}: element points at page {element.page}")
                if element.type in {ElementType.HEADING, ElementType.DOC_TITLE} and not element.text:
                    problems.append(f"page {page.number}: heading without text")
                if element.type is ElementType.TABLE and not element.rows and not element.text:
                    problems.append(f"page {page.number}: empty table")
        return problems

    def plain_text(self) -> str:
        from packages.document_intelligence.normalizer import render_text

        return render_text(self).text

    def to_markdown(self) -> str:
        from packages.document_intelligence.normalizer import render_markdown

        return render_markdown(self)


def parse_markdown_rows(text: str) -> list[list[str]]:
    """把 Markdown 管道表格解析为二维单元格；不是表格时返回空列表。"""
    rows: list[list[str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        rows.append(cells)
    return rows if len(rows) >= 2 else []


def markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    padded = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(padded[0]) + " |", "| " + " | ".join("---" for _ in range(width)) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in padded[1:])
    return "\n".join(lines)
