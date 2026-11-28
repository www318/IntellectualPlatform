"""IR → 规范文本 / Markdown。

规范文本是分块与引用的唯一坐标基准：每个元素记录在文本中的精确区间，
因此分块后仍能回算页码与原文位置。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from packages.document_intelligence.ir import Document, Element, ElementType, markdown_table


@dataclass
class RenderedDocument:
    text: str
    offsets: list[tuple[Element, int, int]] = field(default_factory=list)

    def element_at(self, offset: int) -> Element | None:
        for element, start, end in self.offsets:
            if start <= offset < end:
                return element
        return None


def element_content(element: Element) -> str:
    if element.type is ElementType.TABLE:
        return markdown_table(element.rows) if element.rows else element.text
    if element.type is ElementType.FIGURE:
        return ""
    return element.text


def render_text(document: Document, *, include_marginals: bool = False) -> RenderedDocument:
    text = ""
    offsets: list[tuple[Element, int, int]] = []
    for element in document.elements(include_marginals=include_marginals):
        content = element_content(element).strip()
        if not content:
            continue
        if text:
            text += "\n\n"
        start = len(text)
        text += content
        offsets.append((element, start, len(text)))
    return RenderedDocument(text=text, offsets=offsets)


def render_markdown(document: Document) -> str:
    lines: list[str] = []
    for element in document.elements():
        content = element_content(element).strip()
        if not content:
            continue
        if element.type in {ElementType.DOC_TITLE, ElementType.HEADING}:
            level = element.level or 1
            lines.append(f"{'#' * min(level, 6)} {content}")
        elif element.type is ElementType.TABLE:
            lines.append(content)
        elif element.type is ElementType.FORMULA:
            lines.append(f"$$\n{content}\n$$")
        elif element.type is ElementType.CAPTION:
            lines.append(f"*{content}*")
        else:
            lines.append(content)
    return "\n\n".join(lines)
