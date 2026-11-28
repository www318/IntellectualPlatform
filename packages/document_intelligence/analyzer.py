"""PDF → IPXDocumentIR 编排。

步骤：文本层提取 → 逐页版面/表格/阅读顺序 → 跨页页眉页脚判定 → OCR 兜底（可选）。
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable

from packages.document_intelligence.ir import Document, Element, ElementType, Page
from packages.document_intelligence.layout import analyze_page
from packages.document_intelligence.ocr import OcrEngine, OcrLine
from packages.document_intelligence.pdf.text_layer import TextLine, extract_text_layer

logger = logging.getLogger("ipx.document_intelligence")

PageRenderer = Callable[[bytes, int], bytes]


@dataclass
class AnalysisOptions:
    ocr_engine: OcrEngine | None = None
    render_page: PageRenderer | None = None
    ocr_lang: str = "chi_sim+eng"
    metadata: dict = field(default_factory=dict)


def _ocr_lines(ocr_lines: list[OcrLine], height: float) -> list[TextLine]:
    return [
        TextLine(
            text=line.text,
            bbox=line.bbox,
            font_size=round(max(6.0, line.bbox.height * height), 2),
            font_name="ocr",
            bold=False,
        )
        for line in ocr_lines
        if line.text.strip()
    ]


def _mark_repeated_marginals(document: Document) -> None:
    if len(document.pages) < 2:
        return
    counts: Counter[str] = Counter()
    for page in document.pages:
        seen: set[str] = set()
        for element in page.elements:
            if element.type in {ElementType.HEADER, ElementType.FOOTER}:
                seen.add(element.text.strip())
        counts.update(seen)
    threshold = max(2, math.ceil(len(document.pages) * 0.5))
    for page in document.pages:
        for element in page.elements:
            if element.type not in {ElementType.HEADER, ElementType.FOOTER}:
                continue
            if counts[element.text.strip()] < threshold:
                # 单次出现在页边距的短行更可能是正文/标题，交还给正文流。
                element.type = ElementType.PARAGRAPH


def analyze_pdf(
    payload: bytes,
    *,
    document_id: str = "",
    source: str = "",
    options: AnalysisOptions | None = None,
) -> Document:
    options = options or AnalysisOptions()
    pages = extract_text_layer(payload)
    document_pages: list[Page] = []
    for page_text in pages:
        if page_text.empty and options.ocr_engine is not None and options.render_page is not None:
            try:
                image = options.render_page(payload, page_text.number)
                page_text.lines = _ocr_lines(
                    options.ocr_engine.recognize(image, options.ocr_lang), page_text.height,
                )
                logger.info("page %d used OCR engine=%s", page_text.number, options.ocr_engine.name)
            except Exception as error:
                logger.warning("OCR failed on page %d: %s", page_text.number, error)
        document_pages.append(Page(
            number=page_text.number,
            width=page_text.width,
            height=page_text.height,
            elements=analyze_page(page_text),
        ))
    document = Document(
        document_id=document_id,
        source=source,
        pages=document_pages,
        metadata={"parser": "ipx-native", "page_count": len(document_pages), **options.metadata},
    )
    _mark_repeated_marginals(document)
    return document


def analyze_text(text: str, *, document_id: str = "", source: str = "") -> Document:
    """把纯文本/Markdown 转成单页 IR。

    只识别 Markdown 标题与空行分段；没有版面的纯文本按段落进入 IR，
    这样分块与引用可以和 PDF 走同一条 ``chunk_document`` 路径。
    """
    import re

    page = Page(number=1, width=0.0, height=0.0, elements=[])
    order = 0
    buffer: list[str] = []

    def flush() -> None:
        nonlocal order
        content = "\n".join(buffer).strip()
        buffer.clear()
        if not content:
            return
        order += 1
        page.elements.append(Element(ElementType.PARAGRAPH, 1, order=order, text=content))

    for line in (text or "").splitlines():
        heading = re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if heading:
            flush()
            order += 1
            page.elements.append(Element(
                ElementType.HEADING, 1, order=order,
                text=heading.group(2).strip(), level=len(heading.group(1)),
            ))
            continue
        if not line.strip():
            flush()
            continue
        buffer.append(line.rstrip())
    flush()
    if not page.elements and (text or "").strip():
        page.elements.append(Element(ElementType.PARAGRAPH, 1, order=1, text=text.strip()))
    return Document(
        document_id=document_id,
        source=source,
        pages=[page],
        metadata={"parser": "ipx-native-text", "page_count": 1},
    )
