"""现代 Web 规范：状态、release、租户设置与检索预览。

语料读取与检索全部走 ``services/guidance``；本模块只负责权限、租户设置持久化
与 HTTP 契约（spec §4.7）。检索是咨询性的，语料异常返回 ``reason="error"`` 而不是
500，保证管理面预览不会因为一次坏数据或坏 SQL 整体失败。
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from services.api.database import get_db
from services.api.routers.common import audit, require_admin
from services.api.routers.models import (
    GuidanceScanRequest,
    GuidanceSearchRequest,
    GuidanceSettingsUpdate,
)
from services.api.security import current_user
from services.guidance import checks, corpus
from services.guidance import search as search_service

router = APIRouter()

SKILL_NAME = "web-engineering-guidance"

_DEFAULT_SETTINGS = {
    "enabled": False,
    "pinned_release_id": None,
    "search_limit": 3,
    "budget_chars": 5000,
}


def _release_or_404(db, release_id: str):
    try:
        uuid.UUID(str(release_id))
    except (TypeError, ValueError):
        raise HTTPException(404, "Guidance release not found") from None
    release = corpus.release_by_id(db, release_id)
    if release is None:
        raise HTTPException(404, "Guidance release not found")
    return release


def _settings_view(settings: corpus.TenantSettings | None) -> dict:
    if settings is None:
        return dict(_DEFAULT_SETTINGS)
    return {
        "enabled": settings.enabled,
        "pinned_release_id": settings.pinned_release_id,
        "search_limit": settings.search_limit,
        "budget_chars": settings.budget_chars,
    }


def _skipped(reason: str) -> dict:
    return {
        "matches": [],
        "reason": reason,
        "release_id": None,
        "queried_terms": [],
        "excluded": 0,
        "elapsed_ms": 0,
    }


def _safety_flags(safety: Mapping[str, object]) -> list[str]:
    raw = safety.get("injection_phrases") if safety else None
    if isinstance(raw, (list, tuple)):
        return [str(item) for item in raw]
    return []


def _rate(part: int, total: int) -> float:
    """比例统一保留 4 位小数；分母为 0 时返回 0 而不是报错。"""
    return round(part / total, 4) if total else 0.0


def _count(value) -> int:
    return int(value or 0)


#: 只读 ``run_events`` 的窗口条件；``created_at`` 是实际列名。
_WINDOW = "tenant_id=? AND created_at >= now() - make_interval(days => ?)"


# ---- response models -------------------------------------------------------


class GuidanceStatusModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    master_enabled: bool
    tenant_enabled: bool
    effective_release_id: str | None = None
    release_commit: str | None = None
    guide_count: int
    budget_chars: int
    search_limit: int
    skill_present: bool
    skill_enabled: bool
    releases_count: int


class GuidanceReleaseModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    source: str
    upstream_commit: str
    upstream_url: str
    license: str
    manifest_hash: str
    guide_count: int
    status: str
    imported_at: Any = None
    notes: str


class GuidanceReleaseListModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    releases: list[GuidanceReleaseModel]


class GuidanceReleaseDiffModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    base_release_id: str
    against_release_id: str | None = None
    added: list[str]
    removed: list[str]
    changed: list[str]
    unchanged: list[str]


class GuidanceTriggerMetricModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    total: int
    triggered: int
    rate: float


class GuidanceSearchMetricModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    total: int
    hit: int
    hit_rate: float
    injected_p50: float
    injected_p95: float
    truncated: int
    hit_count: int


class GuidanceRuleMetricModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    rule_id: str
    count: int


class GuidanceVerifyMetricModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    scans: int
    findings: int
    top_rules: list[GuidanceRuleMetricModel]


class GuidanceErrorMetricModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    count: int
    rate: float


class GuidanceMetricsModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    window_days: int
    runs: int
    trigger: GuidanceTriggerMetricModel
    search: GuidanceSearchMetricModel
    retrieve_count: int
    verify: GuidanceVerifyMetricModel
    errors: GuidanceErrorMetricModel


class GuidanceSettingsModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool
    pinned_release_id: str | None = None
    search_limit: int
    budget_chars: int


class GuidanceSearchMatchModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    slug: str
    title: str
    summary: str
    score: int
    title_hits: int
    matched_terms: list[str]
    tags: list[str]
    technologies: list[str]
    content_hash: str
    source_url: str
    snippet: str


class GuidanceSearchResponseModel(BaseModel):
    """Normal hits and the skipped/disabled/error union share one shape."""

    model_config = ConfigDict(extra="allow")

    release_id: str | None = None
    release_commit: str | None = None
    queried_terms: list[str]
    matches: list[GuidanceSearchMatchModel]
    excluded: int
    elapsed_ms: int
    reason: str


class GuidanceFindingModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    rule_id: str
    kind: str
    severity: str
    guide_slug: str
    guide_hash: str
    file: str
    line: int
    excerpt: str
    message: str
    fix_hint: str


class GuidanceScanReportModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    release_id: str
    environment: str
    scanned: dict[str, int]
    summary: dict[str, Any]
    findings: list[GuidanceFindingModel]
    limits: str


class GuidanceGuideModel(BaseModel):
    model_config = ConfigDict(extra="allow")

    release_id: str
    slug: str
    title: str
    summary: str
    body: str
    fallback: str
    tags: list[str]
    technologies: list[str]
    environments: list[str]
    applies_to: list[str]
    baseline: dict[str, Any]
    source_url: str
    content_hash: str
    truncated: bool
    omitted_chars: int
    safety_flags: list[str]


@router.get("/api/guidance/status", response_model=GuidanceStatusModel, response_model_exclude_unset=True)
def guidance_status(auth=Depends(current_user), db=Depends(get_db)):
    """当前租户的开关、有效 release 与入口技能状态。"""
    settings = corpus.settings_for(db, auth["tenant"])
    release = corpus.effective_release(db, settings)
    skill = db.execute(
        "SELECT enabled FROM skill_definitions WHERE tenant_id=? AND name=?",
        (auth["tenant"], SKILL_NAME),
    ).fetchone()
    releases = db.execute("SELECT count(*) AS total FROM guidance_releases").fetchone()
    return {
        "master_enabled": corpus.master_enabled(),
        "tenant_enabled": bool(settings.enabled) if settings else False,
        "effective_release_id": release.id if release else None,
        "release_commit": release.upstream_commit if release else None,
        "guide_count": release.guide_count if release else 0,
        "budget_chars": settings.budget_chars if settings else _DEFAULT_SETTINGS["budget_chars"],
        "search_limit": settings.search_limit if settings else _DEFAULT_SETTINGS["search_limit"],
        "skill_present": skill is not None,
        "skill_enabled": bool(skill["enabled"]) if skill else False,
        "releases_count": int(releases["total"] or 0) if releases else 0,
    }


@router.get("/api/guidance/releases", response_model=GuidanceReleaseListModel, response_model_exclude_unset=True)
def guidance_releases(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    return {
        "releases": [
            {
                "id": release.id,
                "source": release.source,
                "upstream_commit": release.upstream_commit,
                "upstream_url": release.upstream_url,
                "license": release.license,
                "manifest_hash": release.manifest_hash,
                "guide_count": release.guide_count,
                "status": release.status,
                "imported_at": release.imported_at,
                "notes": release.notes,
            }
            for release in corpus.list_releases(db)
        ]
    }


@router.get("/api/guidance/releases/{release_id}/diff", response_model=GuidanceReleaseDiffModel, response_model_exclude_unset=True)
def guidance_release_diff(
    release_id: str,
    against: str | None = None,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """比较两个 release 的指南 slug 与内容哈希。

    ``against`` 缺省时取导入时间早于目标的最近一个 release；没有更早版本时
    返回空对比（目标 release 的全部 slug 记为 added），而不是报错。
    """
    require_admin(db, auth)
    target = _release_or_404(db, release_id)
    if against:
        base = _release_or_404(db, against)
    else:
        row = db.execute(
            "SELECT id FROM guidance_releases "
            "WHERE (imported_at, id) < (?, ?) "
            "ORDER BY imported_at DESC, id DESC LIMIT 1",
            (target.imported_at, target.id),
        ).fetchone()
        base = corpus.release_by_id(db, row["id"]) if row is not None else None

    current = {guide.slug: guide.content_hash for guide in corpus.load_guides(db, target.id)}
    if base is None:
        return {
            "base_release_id": target.id,
            "against_release_id": None,
            "added": sorted(current),
            "removed": [],
            "changed": [],
            "unchanged": [],
        }

    previous = {guide.slug: guide.content_hash for guide in corpus.load_guides(db, base.id)}
    shared = set(previous) & set(current)
    return {
        "base_release_id": target.id,
        "against_release_id": base.id,
        "added": sorted(set(current) - set(previous)),
        "removed": sorted(set(previous) - set(current)),
        "changed": sorted(slug for slug in shared if previous[slug] != current[slug]),
        "unchanged": sorted(slug for slug in shared if previous[slug] == current[slug]),
    }


@router.get("/api/guidance/metrics", response_model=GuidanceMetricsModel, response_model_exclude_unset=True)
def guidance_metrics(
    window_days: int = Query(30, ge=1, le=365),
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """按 ``run_events.payload`` 聚合触发、检索、注入、检查与降级指标。

    只读既有事件表，不新增指标表；空数据或列缺失时返回 0。
    """
    require_admin(db, auth)
    params = (auth["tenant"], window_days)

    runs_row = db.execute(
        f"SELECT count(DISTINCT run_id) AS runs FROM run_events WHERE {_WINDOW}",
        params,
    ).fetchone()
    runs = _count(runs_row["runs"] if runs_row else 0)

    trigger_row = db.execute(
        "SELECT count(*) AS total, "
        "count(*) FILTER (WHERE payload->>'triggered' = 'true') AS triggered "
        f"FROM run_events WHERE {_WINDOW} AND event_type='guidance.trigger'",
        params,
    ).fetchone()
    trigger_total = _count(trigger_row["total"] if trigger_row else 0)
    trigger_hit = _count(trigger_row["triggered"] if trigger_row else 0)

    slugs_count = (
        "CASE WHEN jsonb_typeof(payload->'slugs')='array' "
        "THEN jsonb_array_length(payload->'slugs') ELSE 0 END"
    )
    search_row = db.execute(
        f"SELECT count(*) AS total, "
        f"count(*) FILTER (WHERE {slugs_count} > 0) AS hit, "
        f"COALESCE(sum({slugs_count}), 0) AS hit_count, "
        "count(*) FILTER (WHERE payload->>'truncated' = 'true') AS truncated, "
        "COALESCE(percentile_cont(0.5) WITHIN GROUP (ORDER BY "
        "(CASE WHEN jsonb_typeof(payload->'chars')='number' "
        "THEN (payload->>'chars')::numeric END)), 0) AS injected_p50, "
        "COALESCE(percentile_cont(0.95) WITHIN GROUP (ORDER BY "
        "(CASE WHEN jsonb_typeof(payload->'chars')='number' "
        "THEN (payload->>'chars')::numeric END)), 0) AS injected_p95 "
        f"FROM run_events WHERE {_WINDOW} AND event_type='guidance.search'",
        params,
    ).fetchone()
    search_total = _count(search_row["total"] if search_row else 0)
    search_hit = _count(search_row["hit"] if search_row else 0)

    retrieve_row = db.execute(
        "SELECT count(*) AS total FROM run_events "
        f"WHERE {_WINDOW} AND event_type='guidance.retrieve'",
        params,
    ).fetchone()

    findings_count = (
        "CASE WHEN jsonb_typeof(payload->'findings')='array' "
        "THEN jsonb_array_length(payload->'findings') ELSE 0 END"
    )
    verify_row = db.execute(
        f"SELECT count(*) AS scans, COALESCE(sum({findings_count}), 0) AS findings "
        f"FROM run_events WHERE {_WINDOW} AND event_type='guidance.verify'",
        params,
    ).fetchone()

    rule_rows = db.execute(
        "SELECT item->>'rule_id' AS rule_id, count(*) AS count "
        "FROM run_events e "
        "CROSS JOIN LATERAL jsonb_array_elements("
        "CASE WHEN jsonb_typeof(e.payload->'findings')='array' "
        "THEN e.payload->'findings' ELSE '[]'::jsonb END) AS item "
        "WHERE e.tenant_id=? AND e.created_at >= now() - make_interval(days => ?) "
        "AND e.event_type='guidance.verify' AND item->>'rule_id' IS NOT NULL "
        "GROUP BY item->>'rule_id' "
        "ORDER BY count(*) DESC, rule_id LIMIT 10",
        params,
    ).fetchall()

    error_row = db.execute(
        "SELECT count(*) AS total FROM run_events "
        f"WHERE {_WINDOW} AND event_type='guidance.error'",
        params,
    ).fetchone()
    error_total = _count(error_row["total"] if error_row else 0)

    return {
        "window_days": window_days,
        "runs": runs,
        "trigger": {
            "total": trigger_total,
            "triggered": trigger_hit,
            "rate": _rate(trigger_hit, trigger_total),
        },
        "search": {
            "total": search_total,
            "hit": search_hit,
            "hit_rate": _rate(search_hit, search_total),
            "injected_p50": round(float(search_row["injected_p50"]), 1) if search_row else 0.0,
            "injected_p95": round(float(search_row["injected_p95"]), 1) if search_row else 0.0,
            "truncated": _count(search_row["truncated"] if search_row else 0),
            "hit_count": _count(search_row["hit_count"] if search_row else 0),
        },
        "retrieve_count": _count(retrieve_row["total"] if retrieve_row else 0),
        "verify": {
            "scans": _count(verify_row["scans"] if verify_row else 0),
            "findings": _count(verify_row["findings"] if verify_row else 0),
            "top_rules": [
                {"rule_id": str(row["rule_id"]), "count": _count(row["count"])}
                for row in rule_rows
            ],
        },
        "errors": {"count": error_total, "rate": _rate(error_total, runs)},
    }


@router.get("/api/guidance/settings", response_model=GuidanceSettingsModel, response_model_exclude_unset=True)
def guidance_settings(auth=Depends(current_user), db=Depends(get_db)):
    require_admin(db, auth)
    return _settings_view(corpus.settings_for(db, auth["tenant"]))


@router.patch("/api/guidance/settings", response_model=GuidanceSettingsModel, response_model_exclude_unset=True)
def update_guidance_settings(
    body: GuidanceSettingsUpdate,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """只更新传入字段；固定 release 必须存在且可读。"""
    require_admin(db, auth)
    fields = body.model_dump(exclude_unset=True)
    current = corpus.settings_for(db, auth["tenant"])
    values = {
        "enabled": current.enabled if current else _DEFAULT_SETTINGS["enabled"],
        "pinned_release_id": (
            current.pinned_release_id if current else _DEFAULT_SETTINGS["pinned_release_id"]
        ),
        "search_limit": current.search_limit if current else _DEFAULT_SETTINGS["search_limit"],
        "budget_chars": current.budget_chars if current else _DEFAULT_SETTINGS["budget_chars"],
    }
    if "enabled" in fields:
        values["enabled"] = bool(fields["enabled"])
    if "pinned_release_id" in fields:
        pinned = (fields["pinned_release_id"] or "").strip() or None
        if pinned is not None:
            release = _release_or_404(db, pinned)
            if release.status not in {"published", "deprecated"}:
                raise HTTPException(422, "Guidance release is not usable")
        values["pinned_release_id"] = pinned
    if fields.get("search_limit") is not None:
        values["search_limit"] = int(fields["search_limit"])
    if fields.get("budget_chars") is not None:
        values["budget_chars"] = int(fields["budget_chars"])

    db.execute(
        "INSERT INTO guidance_tenant_settings("
        "tenant_id, enabled, pinned_release_id, search_limit, budget_chars, updated_by, updated_at) "
        "VALUES(?,?,?,?,?,?,now()) "
        "ON CONFLICT(tenant_id) DO UPDATE SET enabled=EXCLUDED.enabled, "
        "pinned_release_id=EXCLUDED.pinned_release_id, search_limit=EXCLUDED.search_limit, "
        "budget_chars=EXCLUDED.budget_chars, updated_by=EXCLUDED.updated_by, updated_at=now()",
        (
            auth["tenant"],
            values["enabled"],
            values["pinned_release_id"],
            values["search_limit"],
            values["budget_chars"],
            auth["sub"],
        ),
    )
    audit(db, auth, "guidance.settings_updated", "guidance_settings", auth["tenant"], fields)
    db.commit()
    return _settings_view(corpus.settings_for(db, auth["tenant"]))


@router.post("/api/guidance/search", response_model=GuidanceSearchResponseModel, response_model_exclude_unset=True)
def search_guidance(
    body: GuidanceSearchRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """检索预览；只返回 snippet，不返回正文。"""
    query = body.query.strip()
    if len(query) < 2:
        raise HTTPException(422, "query must contain at least 2 characters")

    settings = corpus.settings_for(db, auth["tenant"])
    if not corpus.master_enabled() or settings is None or not settings.enabled:
        return _skipped("disabled")

    release = corpus.effective_release(db, settings)
    if release is None:
        return _skipped("no_release")

    try:
        guides = corpus.load_guides(db, release.id)
        result = search_service.search(
            guides,
            query,
            technologies=body.technologies,
            environment=body.environment,
            paths=body.paths,
            limit=body.limit,
        )
    except Exception:  # noqa: BLE001 - 语料不可用时降级为 error，不阻断预览
        return _skipped("error")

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


@router.post("/api/guidance/scan", response_model=GuidanceScanReportModel, response_model_exclude_unset=True)
def scan_guidance(
    body: GuidanceScanRequest,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """对传入文件做确定性检查；静态检查不依赖语料开关。"""
    settings = corpus.settings_for(db, auth["tenant"])
    release = corpus.effective_release(db, settings)
    report = checks.verify(
        [{"path": item.path, "content": item.content} for item in body.files],
        environment=body.environment,
        release_id=release.id if release else "",
    )
    return asdict(report)


@router.get("/api/guidance/guides/{slug}", response_model=GuidanceGuideModel, response_model_exclude_unset=True)
def guidance_guide(
    slug: str,
    release_id: str | None = None,
    max_chars: int = 12000,
    auth=Depends(current_user),
    db=Depends(get_db),
):
    """单篇指南全文；按 ``max_chars`` 截断并标注省略量。"""
    if release_id:
        release = _release_or_404(db, release_id)
    else:
        release = corpus.effective_release(db, corpus.settings_for(db, auth["tenant"]))
        if release is None:
            raise HTTPException(404, "Guidance release not found")

    guide = corpus.get_guide(db, release.id, slug)
    if guide is None:
        raise HTTPException(404, "Guide not found in release")

    limit = max(1, min(20000, int(max_chars)))
    body_text = guide.body or ""
    truncated = len(body_text) > limit
    omitted = len(body_text) - limit if truncated else 0
    if truncated:
        body_text = body_text[:limit].rstrip() + "…"

    return {
        "release_id": release.id,
        "slug": guide.slug,
        "title": guide.title,
        "summary": guide.summary,
        "body": body_text,
        "fallback": guide.fallback,
        "tags": list(guide.tags),
        "technologies": list(guide.technologies),
        "environments": list(guide.environments),
        "applies_to": list(guide.applies_to),
        "baseline": dict(guide.baseline),
        "source_url": guide.source_url,
        "content_hash": guide.content_hash,
        "truncated": truncated,
        "omitted_chars": omitted,
        "safety_flags": _safety_flags(guide.safety),
    }
