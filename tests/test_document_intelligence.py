"""IPX 原生文档智能：IR、版面、阅读顺序、表格与结构化分块。"""
from __future__ import annotations

import pytest

from packages.document_intelligence.analyzer import (
    AnalysisOptions,
    _mark_repeated_marginals,
    analyze_pdf,
    analyze_text,
)
from packages.document_intelligence.chunker import chunk_document
from packages.document_intelligence.ir import BBox, Document, Element, ElementType, Page, markdown_table
from packages.document_intelligence.layout import analyze_page
from packages.document_intelligence.normalizer import render_markdown, render_text
from packages.document_intelligence.ocr import OcrLine, TesseractOcrEngine, _image_size
from packages.document_intelligence.pdf.text_layer import PageText, TextLine


def _line(text: str, x0: float, y0: float, x1: float, y1: float, size: float = 10.0) -> TextLine:
    return TextLine(text=text, bbox=BBox(x0, y0, x1, y1), font_size=size)


def _page(lines: list[TextLine], number: int = 1) -> PageText:
    return PageText(number=number, width=612, height=792, lines=lines)


def test_ir_roundtrip_and_validation():
    table = Element(ElementType.TABLE, 1, bbox=BBox(0.1, 0.3, 0.9, 0.5), rows=[["A", "B"], ["1", "2"]])
    document = Document(
        document_id="doc-1",
        source="handbook.pdf",
        pages=[Page(1, 612, 792, [
            Element(ElementType.DOC_TITLE, 1, order=1, bbox=BBox(0.1, 0.1, 0.9, 0.2), text="员工手册"),
            Element(ElementType.PARAGRAPH, 1, order=2, bbox=BBox(0.1, 0.25, 0.9, 0.3), text="正文"),
            table,
        ])],
    )
    restored = Document.from_dict(document.to_dict())
    assert restored.validate() == []
    assert restored.pages[0].elements[2].rows == [["A", "B"], ["1", "2"]]
    assert "| A | B |" in markdown_table(table.rows)
    assert "员工手册" in render_markdown(restored)
    assert restored.pages[0].elements[0].type is ElementType.DOC_TITLE


def test_invalid_bbox_and_level_are_rejected():
    with pytest.raises(ValueError):
        BBox(0.5, 0.5, 0.4, 0.6)
    with pytest.raises(ValueError):
        Element(ElementType.HEADING, 1, text="x", level=7)


def test_two_column_reading_order_puts_title_first_then_columns():
    page = _page([
        _line("制度总览", 0.1, 0.05, 0.9, 0.09, 18),
        _line("左栏第一段", 0.08, 0.20, 0.46, 0.23),
        _line("右栏第一段", 0.54, 0.20, 0.92, 0.23),
        _line("左栏第二段", 0.08, 0.26, 0.46, 0.29),
        _line("右栏第二段", 0.54, 0.26, 0.92, 0.29),
    ])
    elements = analyze_page(page)
    assert [element.text for element in elements] == [
        "制度总览", "左栏第一段", "左栏第二段", "右栏第一段", "右栏第二段",
    ]


def test_headings_are_classified_and_paragraph_lines_are_merged():
    page = _page([
        _line("ACME 制度", 0.3, 0.08, 0.7, 0.13, 20),
        _line("第一章 总则", 0.1, 0.18, 0.5, 0.21, 12),
        _line("这是第一段内容，", 0.1, 0.25, 0.8, 0.28),
        _line("继续第一段。", 0.1, 0.29, 0.5, 0.32),
        _line("1.1 适用范围", 0.1, 0.40, 0.5, 0.43, 11),
        _line("本制度适用于全体员工。", 0.1, 0.47, 0.85, 0.50),
    ])
    elements = analyze_page(page)
    types = [element.type for element in elements]
    assert types[0] is ElementType.DOC_TITLE
    assert types[1] is ElementType.HEADING
    paragraphs = [element for element in elements if element.type is ElementType.PARAGRAPH]
    assert any("这是第一段内容，继续第一段。" == element.text for element in paragraphs)
    assert types[3] is ElementType.HEADING and elements[3].level >= 2


def test_table_rows_are_detected_and_removed_from_paragraphs():
    page = _page([
        _line("车型  本品  非本品", 0.1, 0.30, 0.8, 0.33),
        _line("艾瑞泽8  15000  10000", 0.1, 0.34, 0.8, 0.37),
        _line("瑞虎8  12000  9000", 0.1, 0.38, 0.8, 0.41),
    ])
    elements = analyze_page(page)
    tables = [element for element in elements if element.type is ElementType.TABLE]
    assert len(tables) == 1
    assert tables[0].rows[0] == ["车型", "本品", "非本品"]
    assert tables[0].rows[1] == ["艾瑞泽8", "15000", "10000"]
    assert all(element.type is ElementType.TABLE for element in elements)


def test_chunker_keeps_offsets_parents_and_table_integrity():
    long_text = "本制度适用于全体员工。" * 20
    document = Document(document_id="d1", pages=[
        Page(1, 612, 792, [
            Element(ElementType.HEADING, 1, order=1, bbox=BBox(0.1, 0.05, 0.8, 0.08), text="第一章 总则", level=1),
            Element(ElementType.PARAGRAPH, 1, order=2, bbox=BBox(0.1, 0.1, 0.9, 0.4), text=long_text),
            Element(ElementType.HEADING, 1, order=3, bbox=BBox(0.1, 0.45, 0.8, 0.48), text="第二章 数据", level=1),
            Element(ElementType.TABLE, 1, order=4, bbox=BBox(0.1, 0.5, 0.9, 0.7), rows=[["车型", "金额"], ["A8", "15000"]]),
        ]),
    ])
    rendered = render_text(document)
    chunks = chunk_document(document, target_chars=80, overlap=10, parent_chars=160)

    assert {chunk.kind for chunk in chunks} == {"parent", "text", "table"}
    for chunk in chunks:
        assert rendered.text[chunk.start:chunk.end] == chunk.text
    table_chunk = next(chunk for chunk in chunks if chunk.kind == "table")
    assert table_chunk.text.startswith("| 车型 | 金额 |")
    assert table_chunk.heading_path == ("第二章 数据",)
    for chunk in chunks:
        if chunk.kind == "text":
            assert chunk.parent_index is not None
            parent = chunks[chunk.parent_index]
            assert chunk.text in parent.text
    assert len([chunk for chunk in chunks if chunk.kind == "text"]) > 1


def test_ocr_tsv_parsing_filters_low_confidence_and_normalizes_boxes():
    tsv = "\n".join([
        "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
        "5\t1\t1\t1\t1\t1\t100\t100\t80\t20\t90\t年假",
        "5\t1\t1\t1\t1\t2\t190\t100\t60\t20\t30\t十五天",
        "5\t1\t1\t1\t2\t1\t100\t140\t80\t20\t88\t制度",
    ])
    engine = TesseractOcrEngine(min_confidence=50)
    lines = engine._parse_tsv(tsv, 1000, 1000)
    assert [line.text for line in lines] == ["年假", "制度"]
    assert lines[0].bbox == BBox(0.1, 0.1, 0.18, 0.12)


def test_png_size_is_read_without_image_library():
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8 + (800).to_bytes(4, "big") + (600).to_bytes(4, "big")
    assert _image_size(png) == (800, 600)


def test_analyzer_uses_ocr_when_text_layer_is_empty(monkeypatch):
    from packages.document_intelligence import analyzer as analyzer_module

    monkeypatch.setattr(analyzer_module, "extract_text_layer", lambda payload: [_page([], number=1)])
    engine = TesseractOcrEngine()
    monkeypatch.setattr(engine, "recognize", lambda image, lang="chi_sim+eng": [
        OcrLine("扫描内容", BBox(0.1, 0.1, 0.6, 0.14), 92),
    ])
    document = analyze_pdf(
        b"%PDF-fake", document_id="scan-1",
        options=AnalysisOptions(ocr_engine=engine, render_page=lambda payload, page: b"image"),
    )
    assert document.validate() == []
    assert any(element.text == "扫描内容" for element in document.elements())


def test_marginals_are_kept_only_when_repeated_across_pages():
    document = Document(pages=[
        Page(number, 612, 792, [
            Element(ElementType.HEADER, number, text="公司制度"),
            Element(ElementType.PARAGRAPH, number, text=f"正文{number}"),
        ]) for number in (1, 2, 3)
    ])
    document.pages[1].elements.insert(0, Element(ElementType.HEADER, 2, text="一次性页眉"))
    _mark_repeated_marginals(document)
    assert document.pages[0].elements[0].type is ElementType.HEADER
    assert document.pages[1].elements[0].type is ElementType.PARAGRAPH


def _make_pdf(lines: list[tuple[str, float, float, float]]) -> bytes:
    def escape(text: str) -> str:
        return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")

    content = "BT\n" + "".join(
        f"/F1 {size} Tf\n1 0 0 1 {x} {y} Tm\n({escape(text)}) Tj\n"
        for text, x, y, size in lines
    ) + "ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{index} 0 obj\n{body}\nendobj\n".encode()
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode()
    output += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(output)


def test_text_analysis_builds_headings_and_paragraphs():
    document = analyze_text("# 总则\n\n员工年假十五天。\n\n## 申请\n\n提前三个工作日。", document_id="text-1", source="a.md")
    assert document.validate() == []
    elements = list(document.elements())
    assert elements[0].type is ElementType.HEADING and elements[0].level == 1
    assert elements[1].type is ElementType.PARAGRAPH
    assert elements[2].type is ElementType.HEADING and elements[2].level == 2
    assert "员工年假十五天" in render_text(document).text


def test_pdf_end_to_end_produces_document_ir():
    payload = _make_pdf([
        ("ACME Policy", 72, 720, 20),
        ("Employees get 15 days of leave.", 72, 690, 10),
        ("Requests need three days notice.", 72, 674, 10),
    ])
    document = analyze_pdf(payload, document_id="policy", source="policy.pdf")
    assert document.validate() == []
    elements = list(document.elements())
    assert any(element.type is ElementType.DOC_TITLE for element in elements)
    assert any("15 days of leave" in element.text for element in elements)
    assert "ACME Policy" in render_markdown(document)
