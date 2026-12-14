"""AI Change Digest：保存本地变更快照、按批审阅、聚合覆盖率与断点续传。

桌面端的 Rust 层负责读取 Git、过滤敏感内容、生成 Diff 和分批；这里不接触
工作区，只接收已经脱敏的快照。模型调用沿用 code_review 的分组契约，但每次
调用都持久化，失败批次也留痕，可按批次重试并计算覆盖率。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from services.api.change_review_contracts import (
    DeleteDigestResponse,
    DigestCoverage,
    DigestDetailResponse,
    DigestEventFrame,
    DigestRecord,
    ReviewRecord,
)
from services.api.cost_ledger import price_usage, resolve_price
from services.api.database import get_db
from services.api.routers.code_review import (
    MAX_GROUPS,
    SYSTEM_PROMPT,
    ReviewFile,
    _strip_json,
    normalize_review_payload,
)
from services.api.routers.common import audit
from services.api.security import current_user
from services.model_gateway.budget import BudgetExceeded, check_budget
from services.model_gateway.client import ChatClient, get_chat_client, profile_client
from services.model_gateway.usage import record_usage

router = APIRouter()

MAX_BATCHES = 200
MAX_FILES = 1000
MAX_FILES_PER_BATCH = 200
DEFAULT_COMPLETION_TOKENS = 12_000


class DigestBatch(BaseModel):
    index: int = Field(ge=1, le=MAX_BATCHES)
    files: list[ReviewFile] = Field(default_factory=list, max_length=MAX_FILES_PER_BATCH)


class DigestRequest(BaseModel):
    branch: str = Field(default="", max_length=200)
    signature: str = Field(default="", max_length=200)
    stats: dict[str, Any] = Field(default_factory=dict)
    files: list[ReviewFile] = Field(default_factory=list, max_length=MAX_FILES)
    batches: list[DigestBatch] = Field(default_factory=list, max_length=MAX_BATCHES)


class AnalyzeRequest(BaseModel):
    model_profile_id: str = Field(default="", max_length=64)
    files: list[ReviewFile] | None = Field(default=None, max_length=MAX_FILES_PER_BATCH)


REDACTED = "[REDACTED: potential credential]"
_TOKEN_RE = re.compile(
    r"\b(akia[a-z0-9]{16}|sk-[a-z0-9_-]{16,}|gh[pousr]_[a-z0-9]{16,}|"
    r"github_pat_[a-z0-9_]{16,}|xox[baprs]-[a-z0-9-]{16,})\b",
    re.I,
)
_ASSIGNMENT_RE = re.compile(
    r"(api[_-]?key|secret|token|password|passwd|private_key|access_key)\s*[:=]\s*"
    r"['\"]?([^'\"\s]{8,})",
    re.I,
)


def _secret_line(line: str) -> bool:
    """服务端纵深防御：即使客户端漏过滤，也不让凭据进入模型或持久化快照。"""
    if "-----begin" in line.lower() and "private key-----" in line.lower():
        return True
    if _TOKEN_RE.search(line):
        return True
    match = _ASSIGNMENT_RE.search(line)
    if not match:
        return False
    value = match.group(2)
    if value.lower() in {"changeme", "placeholder", "example"}:
        return False
    return not value.startswith(("${", "{{"))


def sanitize_diff(diff: str) -> tuple[str, int]:
    kept: list[str] = []
    redacted = 0
    for line in diff.splitlines(keepends=True):
        body, newline = line.rstrip("\r\n"), line[len(line.rstrip("\r\n")) :]
        if _secret_line(body):
            kept.append(REDACTED + newline)
            redacted += 1
        else:
            kept.append(line)
    return "".join(kept), redacted


def sanitize_files(files: list[ReviewFile]) -> tuple[list[ReviewFile], int]:
    cleaned: list[ReviewFile] = []
    total = 0
    for item in files:
        diff, count = sanitize_diff(item.diff)
        total += count
        cleaned.append(item.model_copy(update={"diff": diff}))
    return cleaned, total


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _stamp(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _digest_record(row: dict[str, Any]) -> dict[str, Any]:
    digest = _as_dict(row.get("digest"))
    return {
        "id": str(row["id"]),
        "branch": row.get("branch") or "",
        "signature": row.get("signature") or "",
        "stats": _as_dict(row.get("stats")),
        "fileCount": len(_as_list(digest.get("files"))),
        "batchCount": int(row.get("batch_count") or 0),
        "status": row.get("status") or "prepared",
        "createdAt": _stamp(row.get("created_at")),
        "updatedAt": _stamp(row.get("updated_at")),
    }


def _coverage_digest(row: dict[str, Any]) -> dict[str, Any]:
    """覆盖率需要 JSON 快照本身，再补上数据库里单独存的批次数。"""
    payload = _as_dict(row.get("digest"))
    payload["batchCount"] = int(row.get("batch_count") or 0)
    return payload


def _review_record(row: dict[str, Any]) -> dict[str, Any]:
    result = _as_dict(row.get("result"))
    # 同时给出 CodeReviewResult 的同形字段，桌面端可直接把历史记录送进结果区。
    record = {
        "id": str(row["id"]),
        "digestId": str(row["digest_id"]),
        "batchIndex": int(row.get("batch_index") or 0),
        # SSE 断点续传凭证；客户端重连时带回这个值。
        "sequence": int(row.get("sequence") or 0),
        "model": row.get("model") or "",
        "status": row.get("status") or "ok",
        "error": row.get("error") or "",
        "latencyMs": int(row.get("latency_ms") or 0),
        "latency_ms": int(row.get("latency_ms") or 0),
        "promptTokens": int(row.get("prompt_tokens") or 0),
        "completionTokens": int(row.get("completion_tokens") or 0),
        "estimatedCostUsd": float(row.get("estimated_cost_usd") or 0),
        "retryOf": str(row["retry_of"]) if row.get("retry_of") else None,
        "createdAt": _stamp(row.get("created_at")),
        "created_at": _stamp(row.get("created_at")),
        "groups": _as_list(result.get("groups")),
        "ungrouped": _as_list(result.get("ungrouped")),
        "totals": _as_dict(result.get("totals"))
        or {"files": 0, "additions": 0, "deletions": 0},
        "result": result or None,
    }
    return record


def build_coverage(digest: dict[str, Any], reviews: list[dict[str, Any]]) -> dict[str, Any]:
    """按文件与批次聚合覆盖率；失败批次不冒充已覆盖。

    ``coveredFiles`` 表示模型至少见过该文件（未分组也算见过）；
    ``completeFiles`` 要求该文件所在的所有批次都成功，才是完整审阅。
    """
    files = _as_list(digest.get("files"))
    by_path: dict[str, dict[str, Any]] = {}
    for item in files:
        if isinstance(item, dict) and item.get("path"):
            by_path[str(item["path"])] = item

    required: dict[str, set[int]] = {}
    batch_rows = _as_list(digest.get("batches"))
    if batch_rows:
        for batch in batch_rows:
            if not isinstance(batch, dict):
                continue
            index = int(batch.get("index") or 0)
            for item in _as_list(batch.get("files")):
                path = str(item.get("path") or "") if isinstance(item, dict) else ""
                if path in by_path:
                    required.setdefault(path, set()).add(index)
    else:
        for path in by_path:
            required[path] = {1}

    covered: dict[str, set[int]] = {}
    groups: list[dict[str, Any]] = []
    for review in reviews:
        if review.get("status") != "ok":
            continue
        result = _as_dict(review.get("result"))
        batch_index = int(review.get("batchIndex") or review.get("batch_index") or 0)
        paths: list[str] = []
        for raw in _as_list(result.get("groups")):
            if isinstance(raw, dict):
                paths.extend(str(path) for path in _as_list(raw.get("files")))
        paths.extend(str(path) for path in _as_list(result.get("ungrouped")))
        groups.append(
            {
                "batchIndex": batch_index,
                "title": str((_as_list(result.get("groups")) or [{}])[0].get("title") or "")
                if result.get("groups")
                else "未分组",
                "files": sorted(set(paths)),
            }
        )
        for path in paths:
            if path in by_path:
                covered.setdefault(path, set()).add(batch_index)

    batch_count = int(digest.get("batchCount") or len(_as_list(digest.get("batches"))) or 0)
    completed = {
        int(review.get("batchIndex") or review.get("batch_index") or 0)
        for review in reviews
        if review.get("status") == "ok"
    }
    missing_batches = [index for index in range(1, batch_count + 1) if index not in completed]
    file_rows = []
    for path, item in by_path.items():
        batches = sorted(covered.get(path, set()))
        needed = sorted(required.get(path, set()))
        complete = bool(needed) and set(needed).issubset(completed)
        file_rows.append(
            {
                "path": path,
                "status": "covered" if batches else "missing",
                "complete": complete,
                "batches": batches,
                "requiredBatches": needed,
                "additions": int(item.get("additions") or 0),
                "deletions": int(item.get("deletions") or 0),
            }
        )
    file_rows.sort(key=lambda row: (-(row["additions"] + row["deletions"]), row["path"]))
    covered_files = sum(1 for row in file_rows if row["status"] == "covered")
    complete_files = sum(1 for row in file_rows if row["complete"])
    total_files = len(file_rows)
    return {
        "totalFiles": total_files,
        "coveredFiles": covered_files,
        "missingFiles": total_files - covered_files,
        "percent": round(covered_files * 100 / total_files, 1) if total_files else 0.0,
        "completeFiles": complete_files,
        "completePercent": round(complete_files * 100 / total_files, 1) if total_files else 0.0,
        "totalBatches": batch_count,
        "completedBatches": len(completed),
        "batchPercent": round(len(completed) * 100 / batch_count, 1) if batch_count else 0.0,
        "missingBatches": missing_batches,
        "files": file_rows,
        "batches": groups,
    }


def estimate_cost(
    db,
    tenant_id: str,
    provider: str,
    model: str,
    prompt_chars: int,
    completion_tokens: int = DEFAULT_COMPLETION_TOKENS,
) -> dict[str, Any]:
    """按字符数粗估本次调用成本；真实成本仍由 Cost Ledger 按 usage 结算。"""
    prompt_tokens = max(1, int(prompt_chars / 4))
    price = resolve_price(db, tenant_id, provider, model)
    if not price:
        return {
            "method": "unpriced",
            "promptTokens": prompt_tokens,
            "completionTokens": completion_tokens,
            "costUsd": 0.0,
            "currency": "",
        }
    entries = price_usage(prompt_tokens, completion_tokens, price=price)
    amount = sum((value for _, _, value in entries), Decimal("0"))
    return {
        "method": "chars_per_model_4",
        "promptTokens": prompt_tokens,
        "completionTokens": completion_tokens,
        "costUsd": float(amount),
        "currency": str(price.get("currency") or "USD"),
    }


def _provider_for_profile(db, tenant_id: str, profile_id: str) -> str:
    if not profile_id:
        return ""
    try:
        row = db.execute(
            "SELECT v.name AS provider FROM model_profiles p "
            "JOIN model_providers v ON v.id=p.provider_id AND v.tenant_id=p.tenant_id "
            "WHERE p.id=? AND p.tenant_id=?",
            (profile_id, tenant_id),
        ).fetchone()
    except Exception:  # noqa: BLE001 - 目录不可用时按未定价处理，不阻断审阅
        return ""
    return str(row["provider"]) if row and row.get("provider") else ""


def _client_for(db, auth: dict[str, str], profile_id: str) -> ChatClient | None:
    if profile_id:
        client = profile_client(db, auth["tenant"], profile_id)
        if client is not None:
            return client
    return get_chat_client()


def _load_digest(db, tenant_id: str, digest_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT * FROM change_digests WHERE tenant_id=? AND id=?",
        (tenant_id, digest_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "变更快照不存在")
    return dict(row)


def _load_review(db, tenant_id: str, review_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    row = db.execute(
        "SELECT * FROM change_reviews WHERE tenant_id=? AND id=?",
        (tenant_id, review_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "审阅记录不存在")
    review = dict(row)
    return review, _load_digest(db, tenant_id, str(review["digest_id"]))


def _batch_files(digest: dict[str, Any], batch_index: int) -> list[dict[str, Any]]:
    payload = _as_dict(digest.get("digest"))
    batches = _as_list(payload.get("batches"))
    for batch in batches:
        if isinstance(batch, dict) and int(batch.get("index") or 0) == batch_index:
            return [item for item in _as_list(batch.get("files")) if isinstance(item, dict)]
    if batch_index == 1 and not batches:
        return [item for item in _as_list(payload.get("files")) if isinstance(item, dict)]
    raise HTTPException(404, f"第 {batch_index} 批不存在")


def _insert_review(
    db,
    tenant_id: str,
    *,
    digest_id: str,
    batch_index: int,
    profile_id: str,
    model: str,
    status: str,
    files: list[ReviewFile],
    result: dict[str, Any] | None = None,
    error: str = "",
    latency_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cached_input_tokens: int = 0,
    reasoning_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
    retry_of: str | None = None,
) -> str:
    review_id = str(uuid.uuid4())
    db.execute(
        "INSERT INTO change_reviews("
        "id, tenant_id, digest_id, batch_index, model_profile_id, model, status, "
        "request, result, error, latency_ms, prompt_tokens, completion_tokens, "
        "cached_input_tokens, reasoning_tokens, estimated_cost_usd, retry_of"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            review_id,
            tenant_id,
            digest_id,
            batch_index,
            profile_id,
            model,
            status,
            [item.model_dump() for item in files],
            result,
            error[:1000],
            latency_ms,
            prompt_tokens,
            completion_tokens,
            cached_input_tokens,
            reasoning_tokens,
            estimated_cost_usd,
            retry_of,
        ),
    )
    return review_id


def _analyze(
    db,
    auth: dict[str, str],
    digest: dict[str, Any],
    batch_index: int,
    body: AnalyzeRequest,
    retry_of: str | None = None,
) -> dict[str, Any]:
    if body.files is not None:
        raw_files = [item.model_dump() for item in body.files]
    else:
        raw_files = _batch_files(digest, batch_index)
    if not raw_files:
        raise HTTPException(400, "这一批没有可审阅的文件")
    files = [ReviewFile.model_validate(item) for item in raw_files][:MAX_FILES_PER_BATCH]
    files, _ = sanitize_files(files)

    client = _client_for(db, auth, body.model_profile_id)
    if client is None:
        raise HTTPException(503, "尚未配置可用的模型；请先在模型设置中启用一个 Model Profile")
    try:
        check_budget(db, auth["tenant"])
    except BudgetExceeded as error:
        raise HTTPException(402, str(error)) from None

    provider = _provider_for_profile(db, auth["tenant"], body.model_profile_id)
    branch = str(digest.get("branch") or "")
    prompt = "\n".join(
        [f"分支：{branch or '(unknown)'}", f"批次：{batch_index}", f"文件（共 {len(files)} 个）："]
        + [
            f"\n--- {item.path} ({item.status}, +{item.additions} -{item.deletions})\n"
            + (item.diff or "(无可用 Diff)")
            for item in files
        ]
    )
    estimate = estimate_cost(db, auth["tenant"], provider, getattr(client, "model", ""), len(prompt))
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(max_groups=MAX_GROUPS)},
        {"role": "user", "content": prompt},
    ]
    started = time.monotonic()
    try:
        result = client.complete(messages, temperature=0.1, max_tokens=DEFAULT_COMPLETION_TOKENS)
    except Exception as error:  # noqa: BLE001 - 远端失败必须留痕
        record_usage(
            db,
            auth["tenant"],
            "change_digest",
            model=getattr(client, "model", ""),
            provider=provider,
            latency_ms=int((time.monotonic() - started) * 1000),
            status="error",
            details={"digest_id": str(digest["id"]), "batch_index": batch_index},
        )
        _insert_review(
            db,
            auth["tenant"],
            digest_id=str(digest["id"]),
            batch_index=batch_index,
            profile_id=body.model_profile_id,
            model=getattr(client, "model", ""),
            status="failed",
            files=files,
            error=str(error)[:1000],
            latency_ms=int((time.monotonic() - started) * 1000),
            estimated_cost_usd=estimate["costUsd"],
            retry_of=retry_of,
        )
        db.commit()
        raise HTTPException(503, f"模型调用失败：{str(error)[:200]}") from error

    payload = _strip_json(result.text)
    try:
        groups, ungrouped = normalize_review_payload(payload, files)
    except HTTPException as error:
        # 模型已经真实消耗 token，即使输出不可用也要按实际用量计费；
        # 这里绝不把预估 token 当作事实写进 Ledger。
        record_usage(
            db,
            auth["tenant"],
            "change_digest",
            model=result.model,
            provider=provider,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cached_input_tokens=result.cached_input_tokens,
            reasoning_tokens=result.reasoning_tokens,
            latency_ms=result.latency_ms,
            status="error",
            details={
                "digest_id": str(digest["id"]),
                "batch_index": batch_index,
                "reason": "unusable_model_output",
            },
        )
        _insert_review(
            db,
            auth["tenant"],
            digest_id=str(digest["id"]),
            batch_index=batch_index,
            profile_id=body.model_profile_id,
            model=result.model,
            status="failed",
            files=files,
            error=str(error.detail),
            latency_ms=result.latency_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cached_input_tokens=result.cached_input_tokens,
            reasoning_tokens=result.reasoning_tokens,
            estimated_cost_usd=estimate["costUsd"],
            retry_of=retry_of,
        )
        db.commit()
        raise

    review_id = _insert_review(
        db,
        auth["tenant"],
        digest_id=str(digest["id"]),
        batch_index=batch_index,
        profile_id=body.model_profile_id,
        model=result.model,
        status="ok",
        files=files,
        result={
            "groups": groups,
            "ungrouped": ungrouped,
            "totals": {
                "files": len(files),
                "additions": sum(item.additions for item in files),
                "deletions": sum(item.deletions for item in files),
            },
        },
        latency_ms=result.latency_ms,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cached_input_tokens=result.cached_input_tokens,
        reasoning_tokens=result.reasoning_tokens,
        estimated_cost_usd=estimate["costUsd"],
        retry_of=retry_of,
    )
    db.execute(
        "UPDATE change_digests SET status='reviewed', updated_at=now() "
        "WHERE tenant_id=? AND id=?",
        (auth["tenant"], str(digest["id"])),
    )
    record_usage(
        db,
        auth["tenant"],
        "change_digest",
        model=result.model,
        provider=provider,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cached_input_tokens=result.cached_input_tokens,
        reasoning_tokens=result.reasoning_tokens,
        latency_ms=result.latency_ms,
        status="ok",
        details={
            "digest_id": str(digest["id"]),
            "batch_index": batch_index,
            "estimate_method": estimate["method"],
        },
    )
    audit(
        db,
        auth,
        "change_digest.analyze",
        "change_review",
        review_id,
        {
            "digest_id": str(digest["id"]),
            "batch_index": batch_index,
            "files": len(files),
            "groups": len(groups),
            "model": result.model,
            "estimated_cost_usd": estimate["costUsd"],
        },
    )
    db.commit()
    row = db.execute(
        "SELECT * FROM change_reviews WHERE tenant_id=? AND id=?",
        (auth["tenant"], review_id),
    ).fetchone()
    return _review_record(dict(row))


@router.post(
    "/api/change-reviews/digests",
    responses={200: {"model": DigestRecord}},
)
def create_digest(
    body: DigestRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    digest_id = str(uuid.uuid4())
    # 持久化前也做一次内容脱敏：历史快照不应成为凭据的第二个存放点。
    files, _ = sanitize_files(body.files)
    batches = []
    for batch in body.batches:
        cleaned, _ = sanitize_files(batch.files)
        batches.append({"index": batch.index, "files": [f.model_dump() for f in cleaned]})
    digest = {
        "files": [item.model_dump() for item in files],
        "batches": batches,
    }
    batch_count = len(body.batches) or (1 if body.files else 0)
    db.execute(
        "INSERT INTO change_digests("
        "id, tenant_id, created_by, branch, signature, stats, digest, batch_count, status"
        ") VALUES(?,?,?,?,?,?,?,?,?)",
        (
            digest_id,
            auth["tenant"],
            auth.get("sub") or None,
            body.branch,
            body.signature,
            body.stats,
            digest,
            batch_count,
            "prepared",
        ),
    )
    audit(
        db,
        auth,
        "change_digest.prepare",
        "change_digest",
        digest_id,
        {"files": len(body.files), "batches": batch_count, "branch": body.branch},
    )
    db.commit()
    row = db.execute(
        "SELECT * FROM change_digests WHERE tenant_id=? AND id=?",
        (auth["tenant"], digest_id),
    ).fetchone()
    return _digest_record(dict(row))


@router.get(
    "/api/change-reviews/digests",
    responses={200: {"model": list[DigestRecord]}},
)
def list_digests(auth=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(
        "SELECT * FROM change_digests WHERE tenant_id=? ORDER BY created_at DESC LIMIT 30",
        (auth["tenant"],),
    ).fetchall()
    return [_digest_record(dict(row)) for row in rows]


@router.get(
    "/api/change-reviews/digests/{digest_id}",
    responses={200: {"model": DigestDetailResponse}},
)
def get_digest(digest_id: str, auth=Depends(current_user), db=Depends(get_db)):
    digest = _load_digest(db, auth["tenant"], digest_id)
    reviews = db.execute(
        "SELECT * FROM change_reviews WHERE tenant_id=? AND digest_id=? ORDER BY sequence",
        (auth["tenant"], digest_id),
    ).fetchall()
    coverage = build_coverage(
        _coverage_digest(digest), [_review_record(dict(row)) for row in reviews]
    )
    return {
        **_digest_record(digest),
        "digest": _as_dict(digest.get("digest")),
        "reviews": [_review_record(dict(row)) for row in reviews],
        "coverage": coverage,
    }


@router.delete(
    "/api/change-reviews/digests/{digest_id}",
    responses={200: {"model": DeleteDigestResponse}},
)
def delete_digest(digest_id: str, auth=Depends(current_user), db=Depends(get_db)):
    _load_digest(db, auth["tenant"], digest_id)
    db.execute(
        "DELETE FROM change_digests WHERE tenant_id=? AND id=?",
        (auth["tenant"], digest_id),
    )
    audit(db, auth, "change_digest.delete", "change_digest", digest_id, {})
    db.commit()
    return {"deleted": True}


@router.post(
    "/api/change-reviews/digests/{digest_id}/batches/{batch_index}/analyze",
    responses={200: {"model": ReviewRecord}},
)
def analyze_batch(
    digest_id: str,
    batch_index: int,
    body: AnalyzeRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    digest = _load_digest(db, auth["tenant"], digest_id)
    return _analyze(db, auth, digest, batch_index, body)


@router.post(
    "/api/change-reviews/reviews/{review_id}/retry",
    responses={200: {"model": ReviewRecord}},
)
def retry_review(
    review_id: str,
    body: AnalyzeRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    review, digest = _load_review(db, auth["tenant"], review_id)
    # 幂等：已成功的记录不再调用模型；已成功的历史重试也不重复计费。
    if review.get("status") == "ok":
        return _review_record(review)
    prior = db.execute(
        "SELECT * FROM change_reviews WHERE tenant_id=? AND retry_of=? AND status='ok' "
        "ORDER BY sequence DESC LIMIT 1",
        (auth["tenant"], review_id),
    ).fetchone()
    if prior:
        return _review_record(dict(prior))
    return _analyze(
        db,
        auth,
        digest,
        int(review.get("batch_index") or 1),
        body,
        retry_of=review_id,
    )


@router.get(
    "/api/change-reviews/digests/{digest_id}/coverage",
    responses={200: {"model": DigestCoverage}},
)
def digest_coverage(digest_id: str, auth=Depends(current_user), db=Depends(get_db)):
    digest = _load_digest(db, auth["tenant"], digest_id)
    rows = db.execute(
        "SELECT * FROM change_reviews WHERE tenant_id=? AND digest_id=? ORDER BY sequence",
        (auth["tenant"], digest_id),
    ).fetchall()
    return build_coverage(
        _coverage_digest(digest), [_review_record(dict(row)) for row in rows]
    )


def _frame(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.get(
    "/api/change-reviews/digests/{digest_id}/events",
    responses={
        200: {
            "model": DigestEventFrame,
            "description": "SSE：event=review 时 data 为 ReviewRecord；done/timeout 时为 DigestEventFrame。",
        }
    },
    openapi_extra={
        "responses": {
            "200": {
                "content": {
                    "text/event-stream": {
                        "schema": {
                            "oneOf": [
                                {"$ref": "#/components/schemas/ReviewRecord"},
                                {"$ref": "#/components/schemas/DigestEventFrame"},
                            ]
                        }
                    }
                }
            }
        }
    },
)
async def digest_events(
    digest_id: str,
    request: Request,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """按 sequence 断点续传；完成后收尾，避免前端长连接空转。"""
    digest = await run_in_threadpool(_load_digest, db, auth["tenant"], digest_id)
    try:
        after = int(request.query_params.get("after") or 0)
    except ValueError:
        after = 0
    try:
        timeout = max(1, min(120, int(request.query_params.get("timeout") or 30)))
    except ValueError:
        timeout = 30
    deadline = asyncio.get_running_loop().time() + timeout

    def reviews_since(current: int):
        return db.execute(
            "SELECT * FROM change_reviews "
            "WHERE tenant_id=? AND digest_id=? AND sequence>? ORDER BY sequence",
            (auth["tenant"], digest_id, current),
        ).fetchall()

    def done_batches():
        return db.execute(
            "SELECT COUNT(DISTINCT batch_index) AS done FROM change_reviews "
            "WHERE tenant_id=? AND digest_id=? AND status='ok'",
            (auth["tenant"], digest_id),
        ).fetchone()

    async def events():
        nonlocal after
        idle = 0
        for _ in range(240):
            rows = await run_in_threadpool(reviews_since, after)
            for row in rows:
                record = _review_record(dict(row))
                yield _frame("review", record)
                after = int(row["sequence"])
                idle = 0
            count = await run_in_threadpool(done_batches)
            done = int(count["done"]) if count else 0
            if done >= int(digest.get("batch_count") or 0) > 0:
                yield _frame("done", {"digestId": digest_id, "completedBatches": done})
                break
            idle += 1
            if idle >= 30:
                yield ": keep-alive\n\n"
                idle = 0
            if asyncio.get_running_loop().time() >= deadline:
                yield _frame(
                    "timeout", {"digestId": digest_id, "after": after, "completedBatches": done}
                )
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
