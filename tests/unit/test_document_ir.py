from __future__ import annotations

import pytest

from packages.document_ir import BBox, Block, DocumentIR, Page, chunk_document, from_plain_text


def contract() -> DocumentIR:
    long_text = "甲方应在收到货物后三十日内完成验收。" * 60
    return DocumentIR(
        document_id="doc-1",
        tenant_id="tenant-1",
        source_uri="rustfs://contracts/2026/framework.pdf",
        pages=(Page(1, 595, 842), Page(2, 595, 842)),
        blocks=(
            Block("b1", "heading", "框架采购合同", page=1, level=1),
            Block("b2", "paragraph", "乙方应按季度交付。", page=1, bbox=BBox(0.1, 0.2, 0.9, 0.3)),
            Block("b3", "paragraph", long_text, page=2),
            Block("b4", "image", "", page=2),
        ),
        acl_subjects=frozenset({"user-1", "group:legal"}),
        title="框架采购合同",
    )


def test_document_ir_shape_and_digest():
    document = contract()
    assert document.text.startswith("框架采购合同")
    assert document.blocks_on(2)[0].id == "b3"
    assert document.digest == contract().digest
    assert "user-1" in document.to_dict()["acl_subjects"]


def test_ir_round_trip_is_lossless():
    document = contract()
    assert DocumentIR.from_dict(document.to_dict()) == document


def test_provenance_invariants_are_enforced():
    with pytest.raises(ValueError, match="duplicate block id"):
        DocumentIR(document_id="d", tenant_id="t", source_uri="s", pages=(Page(1),),
                   blocks=(Block("b", "paragraph", "a", page=1), Block("b", "paragraph", "c", page=1)))
    with pytest.raises(ValueError, match="missing page"):
        DocumentIR(document_id="d", tenant_id="t", source_uri="s", pages=(Page(1),),
                   blocks=(Block("b", "paragraph", "a", page=9),))
    with pytest.raises(ValueError, match="non-empty tenant_id"):
        DocumentIR(document_id="d", tenant_id="", source_uri="s")
    with pytest.raises(ValueError, match="requires text"):
        Block("b", "paragraph", "   ")
    with pytest.raises(ValueError, match="within 0..1"):
        BBox(0.0, 0.0, 1.5, 1.0)


def test_chunks_carry_pages_acl_and_stable_ids():
    document = contract()
    chunks = chunk_document(document, max_chars=500, overlap=0)
    assert len(chunks) >= 2
    assert len({chunk.id for chunk in chunks}) == len(chunks)
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert len(chunk.text) <= 502
        assert chunk.acl_subjects == document.acl_subjects
        assert chunk.source_uri == document.source_uri
        assert chunk.page_from is not None and chunk.page_to is not None
        assert chunk.page_from <= chunk.page_to
    assert chunks[0].id == "doc-1:v1:0000"
    assert chunk_document(document, max_chars=500, overlap=0)[0].text == chunks[0].text


def test_single_long_block_is_split_on_sentence_boundaries():
    text = "第一句话。" * 200
    document = DocumentIR(document_id="d", tenant_id="t", source_uri="s", pages=(Page(1),),
                          blocks=(Block("b", "paragraph", text, page=1),))
    chunks = chunk_document(document, max_chars=200)
    assert len(chunks) > 1
    assert all(len(chunk.text) <= 202 for chunk in chunks)
    assert all(chunk.text.endswith("。") for chunk in chunks)


def test_chunk_arguments_are_validated():
    with pytest.raises(ValueError, match="max_chars"):
        chunk_document(contract(), max_chars=10)
    with pytest.raises(ValueError, match="overlap"):
        chunk_document(contract(), max_chars=200, overlap=200)


def test_plain_text_helper_builds_minimal_ir():
    document = from_plain_text(document_id="d", tenant_id="t", source_uri="file://a.txt",
                               text="第一段\n\n第二段", title="备忘")
    assert [block.text for block in document.blocks] == ["第一段", "第二段"]
    assert document.title == "备忘"
