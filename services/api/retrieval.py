from __future__ import annotations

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
    hits = []
    for doc in documents:
        for index, chunk in enumerate(split_chunks(doc["content"])):
            tokens = [token.lower() for token in WORD.findall(chunk)]
            counts = Counter(tokens)
            score = sum(min(counts[term], 3) * count for term, count in query_counts.items())
            if score:
                hits.append({
                    "document_id": doc["id"], "filename": doc["filename"],
                    "chunk_index": index, "text": chunk, "score": score,
                })
    return sorted(hits, key=lambda hit: (-hit["score"], hit["filename"], hit["chunk_index"]))[:limit]


def answer(query: str, hits: list[dict]) -> str:
    if not hits:
        return "知识库中没有找到足够相关的内容，请尝试换一种问法或先上传相关文档。"
    excerpts = "\n".join(f"- {hit['text']}" for hit in hits[:3])
    return f"根据知识库检索到的内容：\n{excerpts}\n\n请结合引用原文核对适用范围与时效。"
