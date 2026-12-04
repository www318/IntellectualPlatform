from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Awaitable, Callable

from services.api.retrieval import answer as extractive_answer
from services.model_gateway.budget import check_budget
from services.model_gateway.client import ChatClient, get_chat_client
from services.model_gateway.usage import record_usage
from services.observability import record_exception, span

logger = logging.getLogger("ipx.model_gateway.answer")

SYSTEM_PROMPT = (
    "你是企业知识库助手。只能依据用户消息中给出的资料回答，不要编造。"
    "引用资料时使用 [1]、[2] 这样的编号标注；资料不足时明确说明缺少什么。"
    "不要提及工具、检索通道或执行方式，不要声称无法调用任何工具；直接依据资料回答。"
    "回答使用与问题相同的语言，保持简洁。"
)


def _context(hits: list[dict], max_items: int = 5, max_chars: int = 1200, facts: list[str] | None = None) -> str:
    blocks: list[str] = []
    if facts:
        # IPX Context：当前有效的时序事实优先于原文片段，来源仍在证据里。
        blocks.append("已知事实：\n" + "\n".join(f"- {fact}" for fact in facts))
    for index, hit in enumerate(hits[:max_items], start=1):
        filename = hit.get("filename", "document")
        version = hit.get("version")
        label = f"{filename}#v{version}" if version else str(filename)
        if hit.get("page_start"):
            end_page = hit.get("page_end") or hit["page_start"]
            label += f" 第{hit['page_start']}页" if end_page == hit["page_start"] else f" 第{hit['page_start']}—{end_page}页"
        # Parent-Child：子块命中后把父章节交给模型，子块本身仍用于引用定位。
        content = hit.get("parent_text") or hit.get("text", "")
        graph = hit.get("graph_context")
        if graph:
            # KG-10：图扩展命中附带关系路径，模型可据此串联多跳事实。
            blocks.append(f"[{index}] {label}\n图谱关系：{graph}\n{str(content)[:max_chars]}")
        else:
            blocks.append(f"[{index}] {label}\n{str(content)[:max_chars]}")
    return "\n\n".join(blocks)


def _replacement_policy_answer(db, tenant_id: str, question: str, hits: list[dict]) -> str | None:
    """Read adjacent rows from the source document for a specific model.

    PDF table rows can be split across retrieval chunks. A single retrieved
    fragment is therefore insufficient to answer a model/trim amount question.
    """
    if "置换政策" not in question or "变化" in question:
        return None
    model = re.split(r"的?置换政策", question, maxsplit=1)[0].strip()
    model = re.sub(r"^(请问|查询|查一下)", "", model).strip()
    model_key = re.sub(r"\s+", "", model)
    if not 3 <= len(model_key) <= 30 or any(word in model_key for word in ("个贷", "和", "哪些")):
        return None
    for hit in hits:
        document_id = hit.get("document_id")
        if not document_id:
            continue
        row = db.execute(
            "SELECT content,filename FROM documents WHERE id=? AND tenant_id=? AND status='indexed'",
            (str(document_id), tenant_id),
        ).fetchone()
        if not row:
            continue
        content = row["content"] or ""
        section_start = content.find("三、置换/报废车置换政策")
        if section_start < 0:
            continue
        section = content[section_start:]
        period = re.search(r"奖励周期[:：]\s*([^；\n]+)", section)
        period_text = re.sub(r"\s+", "", period.group(1)).rstrip("；。") if period else ""
        lines = section.splitlines()
        for position, line in enumerate(lines):
            if model_key not in re.sub(r"\s+", "", line):
                continue
            amount_rows = list(re.finditer(r"(.+?)\s+(\d{4,6})\s+(\d{4,6})(?=\D|$)", line.strip()))
            if not amount_rows:
                continue
            prefix_pattern = r"^" + r"\s*".join(re.escape(char) for char in model_key) + r"\s*"
            variant = re.sub(prefix_pattern, "", amount_rows[0].group(1).strip())
            if variant == amount_rows[0].group(1).strip():
                continue
            rows = [(variant, amount_rows[0].group(2), amount_rows[0].group(3))]
            rows.extend((match.group(1).strip(), match.group(2), match.group(3)) for match in amount_rows[1:])
            for following in lines[position + 1:position + 4]:
                match = re.match(r"^(.+?)\s+(\d{4,6})\s+(\d{4,6})\s*$", following.strip())
                if not match or any(word in match.group(1) for word in ("系列", "款", "版")):
                    break
                rows.append((match.group(1).strip(), match.group(2), match.group(3)))
            page_prefix = "\n".join(lines[:position])
            page_markers = re.findall(r"(?m)^(\d+)/\d+\s*$", page_prefix)
            page = page_markers[-1] if page_markers else "?"
            details = "\n".join(
                f"- {trim}：本品置换 {own} 元/台；非本品置换 {other} 元/台。"
                for trim, own, other in rows
            )
            period_line = f"\n适用周期：{period_text}。" if period_text else ""
            return f"{model_key}的置换政策：\n{details}{period_line}\n来源：《{row['filename']}》第 {page} 页置换政策表。"
    return None


def _log_usage(
    db,
    tenant_id: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: int,
    status: str,
    run_id: str | None = None,
    cached_input_tokens: int = 0,
    reasoning_tokens: int = 0,
) -> None:
    record_usage(
        db, tenant_id, "answer", model=model, prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens, cached_input_tokens=cached_input_tokens,
        reasoning_tokens=reasoning_tokens, latency_ms=latency_ms, status=status,
        run_id=run_id,
    )


def generate_answer(
    db,
    tenant_id: str,
    question: str,
    hits: list[dict],
    *,
    client: ChatClient | None = None,
    facts: list[str] | None = None,
    instructions: str = "",
    run_id: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Answer from retrieved chunks, falling back to the extractive template."""
    citations = []
    for index, hit in enumerate(hits, start=1):
        citations.append({**hit, "citation_index": index})
    structured = _replacement_policy_answer(db, tenant_id, question, hits)
    fallback = {"answer": structured or extractive_answer(question, hits), "citations": citations, "mode": "extractive", "usage": None}
    mode = os.getenv("IPX_ANSWER_MODE", "auto").strip().lower()
    if mode == "extractive" or not hits:
        return fallback
    client = client or get_chat_client()
    if client is None:
        return fallback
    # A budget whose policy is pause/approval refuses the call before it is
    # made; the extractive fallback above is free and stays available.
    check_budget(db, tenant_id, run_id=run_id)

    started = time.monotonic()
    system = SYSTEM_PROMPT if not instructions else f"{SYSTEM_PROMPT}\n\n{instructions}"
    messages = [
        {"role": "system", "content": system},
        *(history or []),
        {"role": "user", "content": f"资料：\n{_context(hits, facts=facts)}\n\n问题：{question}"},
    ]
    with span("ipx.llm.answer", {
        "ipx.tenant_id": tenant_id,
        "ipx.answer_mode": mode,
        "ipx.model": getattr(client, "model", ""),
        "ipx.hit_count": len(hits),
    }) as current:
        try:
            result = client.complete(messages)
        except Exception as error:
            record_exception(current, error)
            logger.warning("model gateway failed; using extractive answer: %s", error)
            _log_usage(db, tenant_id, getattr(client, "model", ""), 0, 0, int((time.monotonic() - started) * 1000), "error", run_id)
            return fallback
        if not result.text:
            _log_usage(db, tenant_id, result.model, result.prompt_tokens, result.completion_tokens, result.latency_ms, "fallback", run_id, result.cached_input_tokens, result.reasoning_tokens)
            return fallback
        _log_usage(db, tenant_id, result.model, result.prompt_tokens, result.completion_tokens, result.latency_ms, "ok", run_id, result.cached_input_tokens, result.reasoning_tokens)
        if current is not None:
            current.set_attribute("ipx.answer_mode", "llm")
            current.set_attribute("ipx.model", result.model)
            current.set_attribute("ipx.prompt_tokens", result.prompt_tokens)
            current.set_attribute("ipx.completion_tokens", result.completion_tokens)
            current.set_attribute("ipx.cached_input_tokens", result.cached_input_tokens)
            current.set_attribute("ipx.reasoning_tokens", result.reasoning_tokens)
            current.set_attribute("ipx.latency_ms", result.latency_ms)
        return {
        "answer": result.text,
        "citations": citations,
        "mode": "llm",
        "usage": {
            "model": result.model,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "cached_input_tokens": result.cached_input_tokens,
            "reasoning_tokens": result.reasoning_tokens,
            "latency_ms": result.latency_ms,
        },
    }


async def stream_answer(
    db,
    tenant_id: str,
    question: str,
    hits: list[dict],
    *,
    client: ChatClient | None = None,
    facts: list[str] | None = None,
    instructions: str = "",
    on_delta: Callable[[str], Awaitable[None]] | None = None,
    run_id: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Answer from retrieved chunks, publishing the text while it is written.

    The blocking ``generate_answer`` stays the default; this path exists for
    the streaming workbench, where the user should watch the answer appear
    instead of waiting for a spinner. The returned dict has the same shape as
    the blocking one, so callers do not need two code paths afterwards.

    ``on_delta`` is awaited for every chunk, which is what lets the caller
    push the text straight to the client.
    """
    citations = []
    for index, hit in enumerate(hits, start=1):
        citations.append({**hit, "citation_index": index})
    structured = _replacement_policy_answer(db, tenant_id, question, hits)
    fallback = {"answer": structured or extractive_answer(question, hits), "citations": citations, "mode": "extractive", "usage": None}
    mode = os.getenv("IPX_ANSWER_MODE", "auto").strip().lower()

    async def publish(text: str) -> None:
        if on_delta is not None and text:
            await on_delta(text)

    if mode == "extractive" or not hits:
        await publish(fallback["answer"])
        return fallback
    client = client or get_chat_client()
    if client is None:
        await publish(fallback["answer"])
        return fallback
    check_budget(db, tenant_id, run_id=run_id)

    started = time.monotonic()
    system = SYSTEM_PROMPT if not instructions else f"{SYSTEM_PROMPT}\n\n{instructions}"
    messages = [
        {"role": "system", "content": system},
        *(history or []),
        {"role": "user", "content": f"资料：\n{_context(hits, facts=facts)}\n\n问题：{question}"},
    ]
    stats: dict[str, Any] = {}
    parts: list[str] = []
    with span("ipx.llm.answer.stream", {
        "ipx.tenant_id": tenant_id,
        "ipx.answer_mode": mode,
        "ipx.model": getattr(client, "model", ""),
        "ipx.hit_count": len(hits),
    }) as current:
        try:
            async for delta in client.stream(messages, stats=stats):
                parts.append(delta)
                await publish(delta)
        except Exception as error:
            record_exception(current, error)
            logger.warning("model gateway stream failed: %s", error)
            produced = "".join(parts)
            elapsed = int((time.monotonic() - started) * 1000)
            model = str(stats.get("model") or getattr(client, "model", ""))
            if not produced:
                # 还没送出任何内容，可以安全地退回摘录答案。
                await publish(fallback["answer"])
                _log_usage(db, tenant_id, model, 0, 0, elapsed, "error", run_id)
                return fallback
            # 已经送出一半：不再补发兜底答案，否则用户会看到两段答案叠在一起。
            _log_usage(db, tenant_id, model, 0, 0, elapsed, "error", run_id)
            return {
                "answer": produced,
                "citations": citations,
                "mode": "llm",
                "usage": {"model": model, "prompt_tokens": 0, "completion_tokens": 0, "latency_ms": elapsed},
            }

    text = "".join(parts).strip()
    model = str(stats.get("model") or getattr(client, "model", ""))
    if not text:
        await publish(fallback["answer"])
        _log_usage(db, tenant_id, model, 0, 0, int((time.monotonic() - started) * 1000), "fallback", run_id)
        return fallback
    _log_usage(
        db, tenant_id, model,
        int(stats.get("prompt_tokens") or 0), int(stats.get("completion_tokens") or 0),
        int(stats.get("latency_ms") or 0), "ok", run_id,
        int(stats.get("cached_input_tokens") or 0), int(stats.get("reasoning_tokens") or 0),
    )
    if current is not None:
        current.set_attribute("ipx.answer_mode", "llm")
        current.set_attribute("ipx.model", model)
        current.set_attribute("ipx.prompt_tokens", int(stats.get("prompt_tokens") or 0))
        current.set_attribute("ipx.completion_tokens", int(stats.get("completion_tokens") or 0))
        current.set_attribute("ipx.cached_input_tokens", int(stats.get("cached_input_tokens") or 0))
        current.set_attribute("ipx.reasoning_tokens", int(stats.get("reasoning_tokens") or 0))
        current.set_attribute("ipx.latency_ms", int(stats.get("latency_ms") or 0))
    return {
        "answer": text,
        "citations": citations,
        "mode": "llm",
        "usage": {
            "model": model,
            "prompt_tokens": int(stats.get("prompt_tokens") or 0),
            "completion_tokens": int(stats.get("completion_tokens") or 0),
            "cached_input_tokens": int(stats.get("cached_input_tokens") or 0),
            "reasoning_tokens": int(stats.get("reasoning_tokens") or 0),
            "latency_ms": int(stats.get("latency_ms") or 0),
        },
    }
