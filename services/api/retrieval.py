from __future__ import annotations

import math
import re
from collections import Counter

WORD = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)


def split_chunks(text: str, size: int = 900, overlap: int = 120) -> list[str]:
    normalized = re.sub(r"\s+", " ", text).strip()
    if len(normalized) <= size:
        return [normalized]
    chunks = []
    start = 0
    while start < len(normalized):
        end = min(start + size, len(normalized))
        if end < len(normalized):
            boundary = normalized.rfind(" ", start + size // 2, end)
            if boundary > start:
                end = boundary
        chunks.append(normalized[start:end].strip())
        if end == len(normalized):
            break
        start = max(start + 1, end - overlap)
    return chunks


def search(query: str, documents: list[dict], limit: int = 5) -> list[dict]:
    terms = [term.lower() for term in WORD.findall(query) if len(term) > 1]
    if not terms:
        return []
    query_counts = Counter(terms)
    corpus = []
    for doc in documents:
        for index, chunk in enumerate(split_chunks(doc["content"])):
            tokens = [token.lower() for token in WORD.findall(chunk)]
            corpus.append({
                "document_id": doc["id"], "filename": doc["filename"],
                "chunk_index": index, "text": chunk, "tokens": tokens,
            })
    if not corpus:
        return []
    avg_length = sum(len(item["tokens"]) for item in corpus) / len(corpus) or 1
    document_frequency = Counter(
        term for item in corpus for term in set(item["tokens"])
    )
    query_chars = set("".join(terms))
    scored = []
    for item in corpus:
        counts = Counter(item["tokens"])
        length = len(item["tokens"]) or 1
        bm25 = 0.0
        for term, qcount in query_counts.items():
            tf = counts[term]
            if tf:
                idf = math.log(1 + (len(corpus) - document_frequency[term] + 0.5) / (document_frequency[term] + 0.5))
                denominator = tf + 1.2 * (1 - 0.75 + 0.75 * length / avg_length)
                bm25 += idf * tf * 2.2 / denominator * min(qcount, 2)
        chunk_chars = set("".join(item["tokens"]))
        semantic = len(query_chars & chunk_chars) / math.sqrt(max(1, len(query_chars) * len(chunk_chars)))
        if bm25 > 0 or semantic > 0:
            item["score"] = round(bm25 + semantic * 0.35, 4)
            item["score_breakdown"] = {"bm25": round(bm25, 4), "character_similarity": round(semantic, 4)}
            item.pop("tokens")
            scored.append(item)
    # BM25 remains primary; character overlap compensates for Chinese tokenization.
    return sorted(
        scored,
        key=lambda hit: (-hit["score"], hit["filename"].casefold(), hit["chunk_index"]),
    )[:limit]


def answer(query: str, hits: list[dict]) -> str:
    if not hits:
        return "知识库中没有找到足够相关的内容，请尝试换一种问法或先上传相关文档。"
    excerpts = "\n".join(f"- {hit['text']}" for hit in hits[:3])
    return f"根据知识库检索到的内容：\n{excerpts}\n\n请结合引用原文核对适用范围与时效。"
