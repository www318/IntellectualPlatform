"""结构感知分块与父子块。

标题决定章节边界；正文按目标长度切分并保留重叠；表格整块保留，不按行切断。
子块记录父块索引，检索命中子块时可由调用方回填父块上下文（Parent-Child）。
"""
from __future__ import annotations

from dataclasses import dataclass

from packages.document_intelligence.ir import Document, ElementType
from packages.document_intelligence.normalizer import RenderedDocument, render_text

PARAGRAPH_BREAK = "\n\n"
SENTENCE_BREAKS = ("。", "；", "！", "？", ". ", "; ")


@dataclass(frozen=True)
class Chunk:
    text: str
    start: int
    end: int
    page_start: int
    page_end: int
    heading_path: tuple[str, ...]
    parent_index: int | None
    chunk_index: int
    kind: str = "text"

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "heading_path": list(self.heading_path),
            "parent_index": self.parent_index,
            "chunk_index": self.chunk_index,
            "kind": self.kind,
        }


@dataclass
class _Section:
    start: int
    end: int
    heading_path: tuple[str, ...]
    items: list[tuple[int, int, str, int, int]]  # start, end, kind, page_start, page_end


def _split_span(
    text: str,
    start: int,
    end: int,
    *,
    target_chars: int,
    overlap: int,
) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    position = start
    while position < end:
        limit = min(position + target_chars, end)
        if limit < end:
            window = text[position:limit]
            cut = max(window.rfind(PARAGRAPH_BREAK), *(window.rfind(token) for token in SENTENCE_BREAKS))
            if cut >= int(target_chars * 0.5):
                limit = position + cut + (2 if window[cut:cut + 2] == PARAGRAPH_BREAK else 1)
        spans.append((position, limit))
        if limit >= end:
            break
        position = max(position + 1, limit - overlap)
    if len(spans) > 1 and spans[-1][1] - spans[-1][0] < max(40, target_chars // 4):
        merged_start = spans[-2][0]
        spans[-2:] = [(merged_start, spans[-1][1])]
    return spans


def _sections(document: Document, rendered: RenderedDocument) -> list[_Section]:
    sections: list[_Section] = []
    stack: list[tuple[int, str]] = []
    current: _Section | None = None

    for element, start, end in rendered.offsets:
        if element.type in {ElementType.DOC_TITLE, ElementType.HEADING}:
            if current is not None:
                current.end = start
                sections.append(current)
            level = element.level or 1
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, element.text))
            current = _Section(start, end, tuple(text for _, text in stack), [])
            continue
        if current is None:
            current = _Section(start, end, (), [])
        else:
            current.end = end
        kind = "table" if element.type is ElementType.TABLE else "text"
        current.items.append((start, end, kind, element.page, element.page))
    if current is not None:
        sections.append(current)
    return [section for section in sections if section.end > section.start]


def _page_range(rendered: RenderedDocument, start: int, end: int) -> tuple[int, int]:
    pages = [element.page for element, item_start, item_end in rendered.offsets if item_start < end and item_end > start]
    return (min(pages), max(pages)) if pages else (1, 1)


def chunk_document(
    document: Document,
    *,
    target_chars: int = 600,
    overlap: int = 80,
    parent_chars: int = 1800,
) -> list[Chunk]:
    """返回父块 + 子块；子块 ``parent_index`` 指向父块在结果中的下标。"""
    rendered = render_text(document)
    parents: list[tuple[int, int, tuple[str, ...]]] = []
    children: list[tuple[int, int, str, tuple[str, ...], int]] = []  # start,end,kind,heading,parent-local-index

    for section in _sections(document, rendered):
        section_children: list[tuple[int, int, str]] = []
        for start, end, kind, _, _ in section.items:
            if kind == "table":
                section_children.append((start, end, "table"))
                continue
            section_children.extend((a, b, "text") for a, b in _split_span(
                rendered.text, start, end, target_chars=target_chars, overlap=overlap,
            ))
        if not section_children:
            continue
        section_children.sort(key=lambda item: item[0])

        windows: list[tuple[int, int]] = []
        cursor = section.start
        while cursor < section.end:
            window_end = min(cursor + parent_chars, section.end)
            if window_end < section.end:
                cut = rendered.text.rfind(PARAGRAPH_BREAK, cursor + parent_chars // 2, window_end)
                if cut > cursor:
                    window_end = cut + 2
            windows.append((cursor, window_end))
            cursor = window_end
        base_index = len(parents)
        for start, end in windows:
            parents.append((start, end, section.heading_path))
        for start, end, kind in section_children:
            parent_local = next(
                (index for index, (a, b) in enumerate(windows) if a < end and b > start),
                len(windows) - 1,
            )
            children.append((start, end, kind, section.heading_path, base_index + parent_local))

    chunks: list[Chunk] = []
    for start, end, heading_path in parents:
        page_start, page_end = _page_range(rendered, start, end)
        chunks.append(Chunk(
            text=rendered.text[start:end],
            start=start,
            end=end,
            page_start=page_start,
            page_end=page_end,
            heading_path=heading_path,
            parent_index=None,
            chunk_index=len(chunks),
            kind="parent",
        ))
    for start, end, kind, heading_path, parent_index in children:
        page_start, page_end = _page_range(rendered, start, end)
        chunks.append(Chunk(
            text=rendered.text[start:end],
            start=start,
            end=end,
            page_start=page_start,
            page_end=page_end,
            heading_path=heading_path,
            parent_index=parent_index,
            chunk_index=len(chunks),
            kind=kind,
        ))
    return chunks
