"""指南语料的只读访问与 release 选择。

语料表 ``guidance_releases`` / ``guidance_guides`` 由导入脚本写入后不可变，
运行时只读、按 ``release_id`` 做进程内缓存。这里不吞数据库读取异常：调用方
（上下文组装、HTTP 路由）自行决定降级方式；只有 JSON 字段的形态兼容在此处理，
因为应用连接把 JSONB 配置成返回原始字符串。
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from services.guidance.models import Guide

_RELEASE_COLUMNS = (
    "id, source, upstream_commit, upstream_url, license, manifest_hash, "
    "guide_count, status, imported_at, notes"
)
_GUIDE_COLUMNS = (
    "release_id, slug, title, summary, body_md, fallback_md, tags, technologies, "
    "environments, applies_to, baseline_json, checks_json, safety_json, "
    "source_path, source_url, content_hash, char_count"
)

#: 进程内 release → guides 缓存；release 不可变，key 用 release_id 即可。
_CACHE: dict[str, list[Guide]] = {}


def master_enabled() -> bool:
    """进程级总开关；默认关闭，与 ``IPX_SKILLS_ENABLED`` 互不绑定。"""
    return os.getenv("IPX_GUIDANCE_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class Release:
    id: str
    source: str = "GoogleChrome/modern-web-guidance"
    upstream_commit: str = ""
    upstream_url: str = ""
    license: str = "Apache-2.0"
    manifest_hash: str = ""
    guide_count: int = 0
    status: str = "published"
    imported_at: datetime | None = None
    notes: str = ""


@dataclass(frozen=True, slots=True)
class TenantSettings:
    tenant_id: str
    enabled: bool = False
    pinned_release_id: str | None = None
    search_limit: int = 3
    budget_chars: int = 5000


def clear_cache() -> None:
    """清空 release 缓存（导入新语料或测试隔离时使用）。"""
    _CACHE.clear()


def settings_for(db, tenant_id: str) -> TenantSettings | None:
    """读取租户设置；行不存在返回 ``None``（等同于全关）。"""
    row = db.execute(
        "SELECT tenant_id, enabled, pinned_release_id, search_limit, budget_chars "
        "FROM guidance_tenant_settings WHERE tenant_id=?",
        (tenant_id,),
    ).fetchone()
    if row is None:
        return None
    pinned = row["pinned_release_id"]
    return TenantSettings(
        tenant_id=str(row["tenant_id"]),
        enabled=bool(row["enabled"]),
        pinned_release_id=str(pinned) if pinned else None,
        search_limit=int(row["search_limit"] or 3),
        budget_chars=int(row["budget_chars"] or 5000),
    )


def release_by_id(db, release_id: str) -> Release | None:
    row = db.execute(
        f"SELECT {_RELEASE_COLUMNS} FROM guidance_releases WHERE id=?",
        (release_id,),
    ).fetchone()
    return _release_from_row(row) if row is not None else None


def effective_release(db, settings: TenantSettings | None) -> Release | None:
    """固定 release 有效则用它，否则取最新 ``published``。

    固定的 release 即使被平台标为 ``deprecated`` 仍可读，保证已固定它的租户
    与历史 run 的来源不失效。
    """
    if settings is not None and settings.pinned_release_id:
        pinned = release_by_id(db, settings.pinned_release_id)
        if pinned is not None and pinned.status in {"published", "deprecated"}:
            return pinned
    row = db.execute(
        f"SELECT {_RELEASE_COLUMNS} FROM guidance_releases WHERE status='published' "
        "ORDER BY imported_at DESC LIMIT 1",
    ).fetchone()
    return _release_from_row(row) if row is not None else None


def list_releases(db, limit: int = 50) -> list[Release]:
    rows = db.execute(
        f"SELECT {_RELEASE_COLUMNS} FROM guidance_releases ORDER BY imported_at DESC LIMIT ?",
        (max(0, limit),),
    ).fetchall()
    return [_release_from_row(row) for row in rows]


def load_guides(db, release_id: str, *, use_cache: bool = True) -> list[Guide]:
    """读取某个 release 的全部指南，按 slug 排序；结果按 release_id 常驻缓存。"""
    key = str(release_id)
    if use_cache and key in _CACHE:
        return list(_CACHE[key])
    rows = db.execute(
        f"SELECT {_GUIDE_COLUMNS} FROM guidance_guides WHERE release_id=?",
        (release_id,),
    ).fetchall()
    guides = [_guide_from_row(row) for row in rows]
    guides.sort(key=lambda guide: guide.slug)
    if use_cache:
        _CACHE[key] = guides
    return list(guides)


def get_guide(db, release_id: str, slug: str) -> Guide | None:
    for guide in load_guides(db, release_id):
        if guide.slug == slug:
            return guide
    return None


def _release_from_row(row) -> Release:
    return Release(
        id=str(row["id"]),
        source=row["source"] or "GoogleChrome/modern-web-guidance",
        upstream_commit=row["upstream_commit"] or "",
        upstream_url=row["upstream_url"] or "",
        license=row["license"] or "Apache-2.0",
        manifest_hash=row["manifest_hash"] or "",
        guide_count=int(row["guide_count"] or 0),
        status=row["status"] or "published",
        imported_at=row["imported_at"],
        notes=row["notes"] or "",
    )


def _guide_from_row(row) -> Guide:
    return Guide(
        release_id=str(row["release_id"]),
        slug=row["slug"] or "",
        title=row["title"] or "",
        summary=row["summary"] or "",
        body=row["body_md"] or "",
        fallback=row["fallback_md"] or "",
        tags=_text_array(row["tags"]),
        technologies=_text_array(row["technologies"]),
        environments=_text_array(row["environments"]),
        applies_to=_text_array(row["applies_to"]),
        baseline=_as_mapping(row["baseline_json"]),
        checks=_as_checks(row["checks_json"]),
        safety=_as_mapping(row["safety_json"]),
        source_path=row["source_path"] or "",
        source_url=row["source_url"] or "",
        content_hash=row["content_hash"] or "",
        char_count=int(row["char_count"] or 0),
    )


def _text_array(value) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    return tuple(str(item) for item in value)


def _load_json(value, fallback):
    """兼容 JSONB 的三种返回形态：原始字符串、已解析结构、``None``。"""
    if value is None:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return fallback
    return value


def _as_mapping(value) -> Mapping[str, object]:
    data = _load_json(value, {})
    return data if isinstance(data, Mapping) else {}


def _as_checks(value) -> tuple[Mapping[str, object], ...]:
    data = _load_json(value, [])
    if not isinstance(data, (list, tuple)):
        return ()
    return tuple(item for item in data if isinstance(item, Mapping))
