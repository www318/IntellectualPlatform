"""变更审阅：把工作区未提交的变更交给模型做语义分组。

桌面端负责读取本机 ``git status`` / ``git diff`` 并把内容传进来——后端没有
工作区访问权。这里只做三件事：校验输入、调用模型、把模型输出归一化成可
渲染的分组；行数统计一律按输入重算，不采信模型给出的数字。
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from services.api.database import get_db
from services.api.routers.common import audit
from services.api.security import current_user
from services.model_gateway.budget import BudgetExceeded, check_budget
from services.model_gateway.client import ChatClient, get_chat_client, profile_client
from services.model_gateway.usage import record_usage

router = APIRouter()

# 大型变更集（monorepo 批量改动）常有数百个文件；文件头 token 很少，
# Diff 另由 TOTAL_DIFF_BUDGET 控制，因此上限放到 1000 避免合法请求被 422 拒绝。
MAX_FILES = 1000
MAX_GROUPS = 8
MAX_DIFF_CHARS = 8000
# 模型上下文有限：只把改动最大的文件的 Diff 送进去，其余文件仅保留路径与
# 行数，让模型仍能把它们归组，又不至于把整个 40k token 塞爆上下文。
TOTAL_DIFF_BUDGET = 30_000

SYSTEM_PROMPT = """你是资深代码审阅助手。用户会给出一个分支里未提交的变更文件列表（含增减行数与部分 Diff）。
请按“变更意图”把文件分组，例如：命令行参数、配置与服务端、分析流程、测试与文档。
规则：
1. 只使用列表中出现的文件路径，不要发明路径；每个文件只归入一组。
2. 先按目录、文件名和统计快速归组，不要逐行阅读所有 Diff；只有判断意图时才看 Diff。
3. 组的 title 不超过 20 字，summary 用 2 句说明“改了什么、有什么风险”，不要复述文件名。
4. 组数不超过 {max_groups}；确实无法归类时留下未分组，不要硬凑。
5. 只输出 JSON，不要 Markdown 代码块或解释。
输出格式：{{"groups":[{{"title":"…","summary":"…","files":["path"]}}]}}"""


class ReviewFile(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    status: str = Field(default="modified", max_length=24)
    additions: int = Field(default=0, ge=0, le=1_000_000)
    deletions: int = Field(default=0, ge=0, le=1_000_000)
    diff: str = Field(default="", max_length=MAX_DIFF_CHARS)


class ReviewGroup(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    title: str
    summary: str
    files: list[str]
    additions: int
    deletions: int


class ReviewTotals(BaseModel):
    model_config = ConfigDict(extra="allow")

    files: int
    additions: int
    deletions: int


class CodeReviewResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    created_at: str
    model: str
    latency_ms: int
    totals: ReviewTotals
    groups: list[ReviewGroup]
    ungrouped: list[str]


class CodeReviewRequest(BaseModel):
    branch: str = Field(default="", max_length=200)
    base: str = Field(default="HEAD", max_length=200)
    model_profile_id: str = Field(default="", max_length=64)
    files: list[ReviewFile] = Field(min_length=1, max_length=MAX_FILES)


def _clean(text: str, limit: int) -> str:
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _strip_json(text: str):
    """模型偶尔会用围栏或前后说明包裹 JSON。"""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    return None


def _dedupe(files: list[ReviewFile]) -> list[ReviewFile]:
    seen: set[str] = set()
    result: list[ReviewFile] = []
    for item in files:
        path = item.path.strip()
        if not path or path in seen:
            continue
        seen.add(path)
        # 二进制或编码损坏的内容对分组没有价值，显式清空而不是送进模型。
        diff = item.diff
        if diff and diff.count("\ufffd") > max(20, len(diff) // 5):
            diff = ""
        result.append(item.model_copy(update={"path": path, "diff": diff}))
    return result


def _fit_budget(files: list[ReviewFile]) -> list[ReviewFile]:
    remaining = TOTAL_DIFF_BUDGET
    kept: dict[str, str] = {}
    for item in sorted(files, key=lambda file: file.additions + file.deletions, reverse=True):
        diff = item.diff
        if remaining <= 0:
            diff = ""
        elif len(diff) > remaining:
            diff = diff[:remaining]
        kept[item.path] = diff
        remaining -= len(diff)
    return [item.model_copy(update={"diff": kept.get(item.path, "")}) for item in files]


def normalize_review_payload(
    payload: object,
    files: list[ReviewFile],
    max_groups: int = MAX_GROUPS,
) -> tuple[list[dict], list[str]]:
    """把模型输出变成可渲染的分组；无法归组时抛 502。

    只接受输入里真实存在的路径，组统计按文件重算，每个文件最多出现一次。
    """
    raw_groups = payload.get("groups") if isinstance(payload, dict) else None
    by_path = {item.path: item for item in files}
    assigned: set[str] = set()
    groups: list[dict] = []
    for item in raw_groups if isinstance(raw_groups, list) else []:
        if not isinstance(item, dict):
            continue
        paths: list[str] = []
        raw_paths = item.get("files")
        for raw in raw_paths if isinstance(raw_paths, list) else []:
            path = str(raw).strip()
            if path in by_path and path not in assigned and path not in paths:
                paths.append(path)
        if not paths:
            continue
        assigned.update(paths)
        groups.append(
            {
                "id": f"g{len(groups) + 1}",
                "title": _clean(str(item.get("title") or ""), 80) or f"变更组 {len(groups) + 1}",
                "summary": _clean(str(item.get("summary") or ""), 600),
                "files": paths,
                "additions": sum(by_path[path].additions for path in paths),
                "deletions": sum(by_path[path].deletions for path in paths),
            }
        )
        if len(groups) >= max_groups:
            break
    if not groups:
        raise HTTPException(502, "模型未能返回可用的变更分组")
    # 模型可能只覆盖部分文件；其余文件在界面上归入“未分组”，不丢数据。
    ungrouped = [item.path for item in files if item.path not in assigned]
    return groups, ungrouped


def _prompt_user(body: CodeReviewRequest, files: list[ReviewFile]) -> str:
    parts = [
        f"分支：{body.branch or '(unknown)'}",
        f"基线：{body.base or 'HEAD'}",
        f"文件（共 {len(files)} 个）：",
    ]
    for item in files:
        parts.append(f"\n--- {item.path} ({item.status}, +{item.additions} -{item.deletions})")
        parts.append(item.diff or "(无可用 Diff)")
    return "\n".join(parts)


def _client_for(db, auth, model_profile_id: str) -> ChatClient | None:
    if model_profile_id:
        client = profile_client(db, auth["tenant"], model_profile_id)
        if client is not None:
            return client
    return get_chat_client()


@router.post("/api/code-reviews", response_model=CodeReviewResult, response_model_exclude_unset=True)
def create_code_review(
    body: CodeReviewRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    files = _fit_budget(_dedupe(body.files))
    client = _client_for(db, auth, body.model_profile_id)
    if client is None:
        raise HTTPException(503, "尚未配置可用的模型；请先在模型设置中启用一个 Model Profile")
    try:
        check_budget(db, auth["tenant"])
    except BudgetExceeded as error:
        raise HTTPException(402, str(error)) from None

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(max_groups=MAX_GROUPS)},
        {"role": "user", "content": _prompt_user(body, files)},
    ]
    started = time.monotonic()
    try:
        # deepseek-flash 会先产生 reasoning tokens；输出上限太小会导致正文为空。
        result = client.complete(messages, temperature=0.1, max_tokens=12000)
    except Exception as error:
        record_usage(
            db, auth["tenant"], "code_review",
            model=getattr(client, "model", ""),
            latency_ms=int((time.monotonic() - started) * 1000),
            status="error",
        )
        raise HTTPException(503, f"模型调用失败：{str(error)[:200]}") from error

    payload = _strip_json(result.text)
    groups, ungrouped = normalize_review_payload(payload, files)

    review_id = str(uuid.uuid4())
    record_usage(
        db, auth["tenant"], "code_review",
        model=result.model, prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        cached_input_tokens=result.cached_input_tokens,
        reasoning_tokens=result.reasoning_tokens,
        latency_ms=result.latency_ms, status="ok",
    )
    audit(
        db, auth, "code_review.analyze", "code_review", review_id,
        {"files": len(files), "groups": len(groups), "model": result.model},
    )
    db.commit()

    return {
        "id": review_id,
        "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "model": result.model,
        "latency_ms": result.latency_ms,
        "totals": {
            "files": len(files),
            "additions": sum(item.additions for item in files),
            "deletions": sum(item.deletions for item in files),
        },
        "groups": groups,
        "ungrouped": ungrouped,
    }
