"""IPX 原生文档智能组件。"""
from __future__ import annotations

from packages.document_intelligence.analyzer import AnalysisOptions, analyze_pdf, analyze_text
from packages.document_intelligence.chunker import Chunk, chunk_document
from packages.document_intelligence.ir import BBox, Document, Element, ElementType, Page
from packages.document_intelligence.normalizer import render_markdown, render_text

__all__ = [
    "AnalysisOptions",
    "BBox",
    "Chunk",
    "Document",
    "Element",
    "ElementType",
    "Page",
    "analyze_pdf",
    "analyze_text",
    "chunk_document",
    "render_markdown",
    "render_text",
]
