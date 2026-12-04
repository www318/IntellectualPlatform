from __future__ import annotations

import math
import os
import re
from collections import Counter, OrderedDict

WORD = re.compile(r"[\w\u4e00-\u9fff]+", re.UNICODE)

#: Tokenising every chunk on every query dominates local BM25 latency. Chunk
#: text is immutable per (tenant, document, version, chunk_index), so cache the
#: token list together with its term counts.
_TOKEN_CACHE: OrderedDict[tuple, tuple[list[str], Counter]] = OrderedDict()
_TOKEN_CACHE_LIMIT = max(100, int(os.getenv("IPX_TOKEN_CACHE_ENTRIES", "20000")))


def _tokens_of(chunk: dict) -> tuple[list[str], Counter]:
    key = (
        str(chunk.get("tenant_id", "")), str(chunk.get("document_id", "")),
        int(chunk.get("version") or 0), int(chunk.get("chunk_index") or 0),
    )
    cached = _TOKEN_CACHE.get(key)
    if cached is not None:
        _TOKEN_CACHE.move_to_end(key)
        return cached
    tokens = [token.lower() for token in WORD.findall(chunk["text"])]
    value = (tokens, Counter(tokens))
    _TOKEN_CACHE[key] = value
    while len(_TOKEN_CACHE) > _TOKEN_CACHE_LIMIT:
        _TOKEN_CACHE.popitem(last=False)
    return value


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
    if "变化" in query:
        for index, hit in enumerate(hits[:5], start=1):
            raw = str(hit.get("text") or "")
            sections = re.search(r"个贷核心变化点[:：](.*?)置换核心变化点[:：](.*?)(?:奇瑞品牌营销中心|（转下页）|$)", raw, re.S)
            if not sections:
                continue
            lines = []
            for label, section in (("个贷", sections.group(1)), ("置换", sections.group(2))):
                for clause in re.split(r"（[一二三四五六]）", section)[1:]:
                    clause = re.sub(r"\s+", "", clause).strip("；。 ")
                    clause = re.sub(r"[一二三四五六]、$", "", clause).rstrip("；。 ")
                    if clause:
                        lines.append(f"- {label}：{clause}。[{index}]")
            if lines:
                return "根据文件所列核心变化：\n" + "\n".join(lines[:8]) + "\n\n具体车型、金额及互斥条件请以原文政策表为准。"
    # The fallback is an excerpt view, not an LLM summary. Keep it short enough
    # for chat clients and make every excerpt traceable to a citation.
    excerpts: list[str] = []
    seen: set[str] = set()
    for index, hit in enumerate(hits[:5], start=1):
        raw = str(hit.get("text") or "")
        segments = re.split(r"(?<=[。；!?！？])\s*|\n+", raw)
        candidates = [re.sub(r"\s+", " ", part).strip() for part in segments]
        candidates = [part for part in candidates if len(part) >= 12]
        if not candidates:
            candidates = [re.sub(r"\s+", " ", raw).strip()]
        query_chars = set(re.sub(r"\s+", "", query))
        identifiers = [re.sub(r"\s+", "", item).casefold() for item in re.findall(r"[\u4e00-\u9fff]{2,8}\s*\d+[A-Za-z0-9]*", query)]
        candidates.sort(key=lambda part: (
            -sum(identifier in re.sub(r"\s+", "", part).casefold() for identifier in identifiers),
            -len(query_chars & set(part)) / max(1, len(part) ** 0.5),
            raw.find(part[:12]),
        ))
        for part in candidates:
            key = part[:80]
            if key in seen or not part:
                continue
            seen.add(key)
            excerpt = part[:240].rstrip()
            if len(part) > 240:
                excerpt += "…"
            start_page, end_page = hit.get("page_start"), hit.get("page_end")
            page_label = f" 第{start_page}页" if start_page and start_page == end_page else (f" 第{start_page}—{end_page}页" if start_page and end_page else "")
            excerpts.append(f"[{index}]{page_label} {excerpt}")
            break
        if len(excerpts) >= 4:
            break
    return "根据知识库检索到的内容（原文摘录，非自动总结）：\n" + "\n".join(excerpts) + "\n\n请核对原文中的适用车型、条件和有效期。"


def split_chunks_with_offsets(text: str, size: int = 900, overlap: int = 120) -> list[tuple[int, int, str]]:
    """Split the original text while keeping exact character offsets.

    Unlike split_chunks(), whitespace is preserved so text[start:end] always
    reconstructs the returned chunk exactly.
    """
    if not text:
        return []
    chunks: list[tuple[int, int, str]] = []
    start, total = 0, len(text)
    while start < total:
        end = min(start + size, total)
        if end < total:
            boundary = text.rfind(" ", start + size // 2, end)
            if boundary > start:
                end = boundary
        raw = text[start:end]
        stripped = raw.strip()
        if stripped:
            chunk_start = start + (len(raw) - len(raw.lstrip()))
            chunks.append((chunk_start, chunk_start + len(stripped), stripped))
        if end >= total:
            break
        start = max(start + 1, end - overlap)
    return chunks


def bm25_rank(query: str, chunks: list[dict], limit: int = 30) -> list[dict]:
    """Score pre-chunked rows with the same BM25 variant used by search()."""
    terms = [term.lower() for term in WORD.findall(query) if len(term) > 1]
    if not terms or not chunks:
        return []
    query_counts = Counter(terms)
    corpus = [(chunk, *_tokens_of(chunk)) for chunk in chunks]
    avg_length = sum(len(tokens) for _, tokens, _ in corpus) / len(corpus) or 1
    document_frequency = Counter(term for _, tokens, _ in corpus for term in set(tokens))
    query_chars = set("".join(terms))
    scored = []
    for item, tokens, counts in corpus:
        length = len(tokens) or 1
        bm25 = 0.0
        for term, qcount in query_counts.items():
            tf = counts[term]
            if tf:
                idf = math.log(1 + (len(corpus) - document_frequency[term] + 0.5) / (document_frequency[term] + 0.5))
                denominator = tf + 1.2 * (1 - 0.75 + 0.75 * length / avg_length)
                bm25 += idf * tf * 2.2 / denominator * min(qcount, 2)
        chunk_chars = set("".join(tokens))
        semantic = len(query_chars & chunk_chars) / math.sqrt(max(1, len(query_chars) * len(chunk_chars)))
        if bm25 > 0 or semantic > 0:
            hit = dict(item)
            hit["score"] = round(bm25 + semantic * 0.35, 4)
            hit["score_breakdown"] = {"bm25": round(bm25, 4), "character_similarity": round(semantic, 4)}
            scored.append(hit)
    return sorted(scored, key=lambda hit: (-hit["score"], hit["filename"].casefold(), hit["chunk_index"]))[:limit]


def rrf_fuse(rankings: list[list[dict]], k: int = 60, weights: list[float] | None = None) -> list[dict]:
    """Fuse ranked lists with Reciprocal Rank Fusion, keyed by chunk identity.

    The score arithmetic runs in the Rust kernel (``engines/rust-executor``)
    when it is built; the Python loop below is the reference implementation and
    produces the same numbers.
    """
    from services.api import native

    weights = weights or [1.0] * len(rankings)
    merged: dict[tuple[str, int, int], dict] = {}
    order: list[tuple[str, int, int]] = []
    per_list: list[list[tuple[tuple[str, int, int], int]]] = []
    for weight, ranking in zip(weights, rankings):
        pairs: list[tuple[tuple[str, int, int], int]] = []
        for rank, hit in enumerate(ranking):
            key = (str(hit.get("document_id", "")), int(hit.get("version") or 0), int(hit.get("chunk_index") or 0))
            entry = merged.get(key)
            if entry is None:
                entry = {**hit, "score": 0.0, "retrieval": {}}
                merged[key] = entry
                order.append(key)
            entry["retrieval"].setdefault("ranks", []).append({"rank": rank + 1, "weight": weight})
            pairs.append((key, rank + 1))
        per_list.append(pairs)

    if not order:
        return []
    positions = {key: index for index, key in enumerate(order)}
    matrix = []
    for pairs in per_list:
        row = [0] * len(order)
        for key, rank in pairs:
            row[positions[key]] = rank
        matrix.append(row)
    scores = native.rrf_fuse_scores(matrix, weights, float(k))
    if scores is None:
        scores = [
            sum(weight / (k + row[index]) for weight, row in zip(weights, matrix) if row[index])
            for index in range(len(order))
        ]
    fused = []
    for key, score in zip(order, scores):
        entry = merged[key]
        entry["score"] = round(score, 6)
        entry["score_breakdown"] = {**entry.get("score_breakdown", {}), "rrf": entry["score"]}
        fused.append(entry)
    return sorted(fused, key=lambda hit: (-hit["score"], str(hit.get("filename", "")).casefold(), hit["chunk_index"]))
