from __future__ import annotations


def test_split_chunks_with_offsets_reconstructs_original_text():
    from services.api.retrieval import split_chunks_with_offsets

    text = "第一段：员工每年享有二十天年假。\n\n第二段：采购合同超过一百万元需要审批。" * 40
    chunks = split_chunks_with_offsets(text, size=100, overlap=20)
    assert len(chunks) > 1
    for start, end, chunk in chunks:
        assert text[start:end] == chunk
        assert chunk


def test_split_chunks_with_offsets_handles_cjk_without_spaces():
    from services.api.retrieval import split_chunks_with_offsets

    text = "知识库内容" * 300
    chunks = split_chunks_with_offsets(text, size=50, overlap=5)
    assert len(chunks) > 1
    assert all(len(chunk) <= 50 for _, _, chunk in chunks)
    for start, end, chunk in chunks:
        assert text[start:end] == chunk


def test_bm25_rank_prefers_matching_chunk():
    from services.api.retrieval import bm25_rank

    chunks = [
        {"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 0, "text": "员工年假为二十天", "start_offset": 0, "end_offset": 8},
        {"document_id": "d1", "filename": "a.md", "version": 1, "chunk_index": 1, "text": "采购合同需要审批", "start_offset": 9, "end_offset": 17},
    ]
    hits = bm25_rank("年假几天", chunks)
    assert hits and hits[0]["chunk_index"] == 0


def test_rrf_fuse_merges_by_chunk_identity_and_orders():
    from services.api.retrieval import rrf_fuse

    a = {"document_id": "d1", "version": 1, "chunk_index": 0, "filename": "a.md", "text": "x"}
    b = {"document_id": "d1", "version": 1, "chunk_index": 1, "filename": "a.md", "text": "y"}
    fused = rrf_fuse([[a, b], [b]], k=60, weights=[1.0, 1.0])
    assert fused[0]["chunk_index"] == 1
    assert fused[0]["score"] > fused[1]["score"]


def test_extractive_excerpt_prefers_exact_vehicle_in_long_chunk():
    from services.api.retrieval import answer

    text = "瑞虎7PLUS个贷政策与置换政策不同享。\n瑞虎7L的置换与个贷政策不能同时享受。"
    result = answer("瑞虎7L的置换与个贷政策能否同时享受？", [{"text": text, "page_start": 12, "page_end": 12}])
    assert "[1] 第12页 瑞虎7L" in result
