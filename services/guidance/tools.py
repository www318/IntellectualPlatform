"""P1 内置工具：``web_guidance_search`` / ``web_guidance_retrieve`` / ``web_guidance_verify``。

与 HTTP 路由共享 ``services/guidance`` 的语料与检索层，但契约不同：参数错误、
开关关闭与 retrieve 次数超限都返回结构化结果，绝不让一次工具调用把整个 run
抛成 failed。``state`` 由调用点按 run 持有，只记录 retrieve 次数。
"""
from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, is_dataclass
from typing import Any

from services.guidance import corpus
from services.guidance import search as search_service

ENVIRONMENTS = {"web", "tauri-macos", "tauri-windows", "tauri-linux", "unknown"}
MAX_TECHNOLOGIES = 10
DEFAULT_SEARCH_LIMIT = 5
MAX_SEARCH_LIMIT = 10
MAX_RETRIEVES = 3
DEFAULT_MAX_CHARS = 12000
MAX_MAX_CHARS = 20000
MAX_FILES = 10
MAX_FILE_CHARS = 200_000


def _invalid(code: str, detail: str) -> dict[str, Any]:
    return {"error": code, "detail": detail}


async def run_tool(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    db,
    tenant_id: str,
    run_id: str | None = None,
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    state: dict[str, Any] | None = None,
) -> dict:
    """Dispatch one guidance builtin call; never raises for expected failures."""
    args = arguments if isinstance(arguments, Mapping) else {}
    memory = state if isinstance(state, dict) else {}
    if tool_name == "web_guidance_search":
        return _search(args, db=db, tenant_id=tenant_id)
    if tool_name == "web_guidance_retrieve":
        return await _retrieve(args, db=db, tenant_id=tenant_id, emit=emit, memory=memory)
    if tool_name == "web_guidance_verify":
        return _verify(args)
    return _invalid("unknown_tool", f"{tool_name} is not a guidance tool")


def _search(args: Mapping[str, Any], *, db, tenant_id: str) -> dict:
    query = args.get("query")
    if not isinstance(query, str):
        return _invalid("invalid_query", "query must be a string")
    query = query.strip()
    if not 2 <= len(query) <= 500:
        return _invalid("invalid_query", "query must contain between 2 and 500 characters")

    technologies = args.get("technologies", [])
    if technologies is None:
        technologies = []
    if (
        not isinstance(technologies, (list, tuple))
        or len(technologies) > MAX_TECHNOLOGIES
        or any(not isinstance(item, str) for item in technologies)
    ):
        return _invalid(
            "invalid_technologies", "technologies must be a list of at most 10 strings"
        )

    environment = args.get("environment", "web")
    if not isinstance(environment, str) or environment.strip().lower() not in ENVIRONMENTS:
        return _invalid(
            "invalid_environment", f"environment must be one of {sorted(ENVIRONMENTS)}"
        )
    environment = environment.strip().lower()

    limit = args.get("limit", DEFAULT_SEARCH_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_SEARCH_LIMIT:
        return _invalid("invalid_limit", "limit must be an integer between 1 and 10")

    settings = corpus.settings_for(db, tenant_id)
    if not corpus.master_enabled() or settings is None or not settings.enabled:
        return {"matches": [], "reason": "disabled"}
    release = corpus.effective_release(db, settings)
    if release is None:
        return {"matches": [], "reason": "no_release"}

    try:
        result = search_service.search(
            corpus.load_guides(db, release.id),
            query,
            technologies=technologies,
            environment=environment,
            limit=limit,
        )
    except Exception:  # noqa: BLE001 - 语料异常降级为 error，不阻断 run
        return {"matches": [], "reason": "error"}

    return {
        "release_id": release.id,
        "release_commit": release.upstream_commit,
        "queried_terms": list(result.queried_terms),
        "matches": [
            {
                "slug": match.guide.slug,
                "title": match.guide.title,
                "summary": match.guide.summary,
                "score": match.score,
                "title_hits": match.title_hits,
                "matched_terms": list(match.matched_terms),
                "tags": list(match.guide.tags),
                "technologies": list(match.guide.technologies),
                "content_hash": match.guide.content_hash,
                "source_url": match.guide.source_url,
                "snippet": search_service.snippet(match.guide),
            }
            for match in result.matches
        ],
        "excluded": result.excluded,
        "elapsed_ms": result.elapsed_ms,
        "reason": "ok",
    }


async def _retrieve(
    args: Mapping[str, Any],
    *,
    db,
    tenant_id: str,
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None,
    memory: dict[str, Any],
) -> dict:
    slug = args.get("slug")
    if not isinstance(slug, str) or not slug.strip():
        return _invalid("invalid_slug", "slug is required")
    slug = slug.strip()
    if len(slug) > 160:
        return _invalid("invalid_slug", "slug must be at most 160 characters")

    release_id = args.get("release_id")
    if release_id is not None:
        if not isinstance(release_id, str) or not release_id.strip():
            return _invalid("invalid_release_id", "release_id must be a non-empty string")
        release_id = release_id.strip()

    max_chars = args.get("max_chars", DEFAULT_MAX_CHARS)
    if (
        isinstance(max_chars, bool)
        or not isinstance(max_chars, int)
        or not 1 <= max_chars <= MAX_MAX_CHARS
    ):
        return _invalid(
            "invalid_max_chars", "max_chars must be an integer between 1 and 20000"
        )

    if int(memory.get("retrieve_count", 0) or 0) >= MAX_RETRIEVES:
        return {"error": "retrieve_limit_reached", "retryable": False}

    if release_id is not None:
        release = _release_by_id(db, release_id)
        if release is None:
            return {"error": "release_not_found"}
    else:
        release = corpus.effective_release(db, corpus.settings_for(db, tenant_id))
        if release is None:
            return {"error": "no_release"}

    guide = corpus.get_guide(db, release.id, slug)
    if guide is None:
        return {"error": "guide_not_found"}

    memory["retrieve_count"] = int(memory.get("retrieve_count", 0) or 0) + 1

    body = guide.body or ""
    truncated = len(body) > max_chars
    omitted_chars = len(body) - max_chars if truncated else 0
    if truncated:
        body = body[:max_chars].rstrip() + "…"

    if emit is not None:
        await emit({
            "type": "guidance.retrieve",
            "release_id": release.id,
            "slug": guide.slug,
            "content_hash": guide.content_hash,
            "chars": len(body),
            "truncated": truncated,
        })

    return {
        "release_id": release.id,
        "slug": guide.slug,
        "title": guide.title,
        "body": body,
        "fallback": guide.fallback,
        "tags": list(guide.tags),
        "technologies": list(guide.technologies),
        "source_url": guide.source_url,
        "content_hash": guide.content_hash,
        "truncated": truncated,
        "omitted_chars": omitted_chars,
    }


def _release_by_id(db, release_id: str):
    try:
        uuid.UUID(release_id)
    except (TypeError, ValueError):
        return None
    return corpus.release_by_id(db, release_id)


def _verify(args: Mapping[str, Any]) -> dict:
    files = args.get("files")
    if not isinstance(files, (list, tuple)) or not 1 <= len(files) <= MAX_FILES:
        return _invalid("invalid_files", "files must be a list of 1 to 10 items")

    normalized: list[dict[str, str]] = []
    for item in files:
        if not isinstance(item, Mapping):
            return _invalid("invalid_files", "each file must be an object with path and content")
        path = item.get("path")
        content = item.get("content")
        if not isinstance(path, str) or not path.strip():
            return _invalid("invalid_files", "each file requires a non-empty path")
        if len(path) > 240:
            return _invalid("invalid_files", f"path exceeds 240 characters: {path}")
        if not isinstance(content, str):
            return _invalid("invalid_files", "each file requires string content")
        if len(content) > MAX_FILE_CHARS:
            return _invalid("invalid_files", f"file {path} exceeds 200000 characters")
        normalized.append({"path": path, "content": content})

    environment = args.get("environment", "web")
    if not isinstance(environment, str) or environment.strip().lower() not in ENVIRONMENTS:
        return _invalid(
            "invalid_environment", f"environment must be one of {sorted(ENVIRONMENTS)}"
        )
    environment = environment.strip().lower()

    try:
        from services.guidance.checks import verify
    except ImportError:
        return {"error": "verify_unavailable"}

    report = verify(normalized, environment=environment)
    if isinstance(report, Mapping):
        return dict(report)
    if is_dataclass(report) and not isinstance(report, type):
        return asdict(report)
    return {"report": report}
