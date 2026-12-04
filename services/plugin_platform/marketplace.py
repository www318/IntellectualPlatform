"""插件市场上架与审核（PLG-11）。

状态机（唯一写入口在这里，路由只做参数与权限校验）::

    submitted → in_review → approved → published
              ↘ rejected（可再次提交产生新行）
    submitted/in_review → withdrawn

* ``plugin_listings`` 是发布面：只有 ``published=true`` 的行进目录，
  ``visibility='public'`` 对其他租户可见（RLS 已编码该规则）；
* ``plugin_reviews`` 记录每次状态推进，形成审核时间线；
* 幂等：对已处于目标状态的提交重复同一决策返回原行，不报错、不重复写。
"""
from __future__ import annotations

import uuid
from typing import Any, Mapping

SUBMISSION_STATUSES = (
    "submitted", "in_review", "approved", "rejected", "published", "withdrawn",
)

#: 可以做出审核决策（approve/reject）的状态。
DECIDABLE = ("submitted", "in_review")

#: 可以发布的状态。
PUBLISHABLE = ("approved",)


class MarketplaceError(RuntimeError):
    """市场操作失败；``status`` 是建议的 HTTP 状态码。"""

    def __init__(self, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _listing(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "plugin_id": str(row["plugin_id"]),
        "title": row["title"],
        "summary": row["summary"],
        "category": row["category"],
        "visibility": row["visibility"],
        "published": bool(row["published"]),
        "latest_version_id": str(row["latest_version_id"])
        if row["latest_version_id"] else None,
        "publisher": row["publisher"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _submission(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "plugin_id": str(row["plugin_id"]),
        "version_id": str(row["version_id"]) if row["version_id"] else None,
        "status": row["status"],
        "note": row["note"],
        "decided_by": str(row["decided_by"]) if row["decided_by"] else None,
        "decided_at": row["decided_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _review(row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "submission_id": str(row["submission_id"]),
        "actor": str(row["actor"]) if row["actor"] else None,
        "action": row["action"],
        "note": row["note"],
        "created_at": row["created_at"],
    }


def _log_review(db, tenant_id: str, submission_id: str, actor: str | None,
                action: str, note: str = "") -> None:
    db.execute(
        "INSERT INTO plugin_reviews"
        "(id,tenant_id,submission_id,actor,action,note) "
        "VALUES(?,?,?,?,?,?)",
        (
            str(uuid.uuid4()), tenant_id, submission_id,
            _uuid_or_none(actor), action, note,
        ),
    )


def _uuid_or_none(value: str | None):
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------

def list_listings(db, tenant_id: str, *, q: str = "", category: str = "",
                  include_unpublished: bool = False) -> list[dict[str, Any]]:
    """目录：本租户行 + 跨租户 public 行（RLS 只是纵深防御，这里显式裁剪）。"""
    clauses = ["(tenant_id = ? OR (published AND visibility = 'public'))"]
    values: list[Any] = [tenant_id]
    if not include_unpublished:
        clauses.append("published = true")
    if category:
        clauses.append("category = ?")
        values.append(category)
    if q:
        clauses.append("(lower(title) LIKE ? OR lower(summary) LIKE ?)")
        needle = f"%{q.lower()}%"
        values.extend([needle, needle])
    where = f"WHERE {' AND '.join(clauses)}"
    rows = db.execute(
        "SELECT * FROM plugin_listings "
        f"{where} ORDER BY updated_at DESC LIMIT 200",
        tuple(values),
    ).fetchall()
    return [_listing(row) for row in rows]


def get_listing(db, tenant_id: str, listing_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM plugin_listings "
        "WHERE id = ? AND (tenant_id = ? "
        "    OR (published AND visibility = 'public')) LIMIT 1",
        (listing_id, tenant_id),
    ).fetchone()
    return _listing(row) if row else None


def upsert_listing(
    db, *, tenant_id: str, plugin_id: str, title: str, summary: str = "",
    category: str = "", visibility: str = "tenant", publisher: str = "",
    latest_version_id: str | None = None, published: bool = True,
) -> dict[str, Any]:
    """发布 / 更新目录条目（同插件唯一；发布幂等）。"""
    if visibility not in ("tenant", "public"):
        raise MarketplaceError(f"unsupported visibility: {visibility}")
    row = db.execute(
        "SELECT id FROM plugin_listings WHERE tenant_id = ? AND plugin_id = ?",
        (tenant_id, plugin_id),
    ).fetchone()
    if row:
        db.execute(
            "UPDATE plugin_listings SET title=?, summary=?, category=?, "
            "    visibility=?, published=?, latest_version_id=?, "
            "    publisher=?, updated_at=now() "
            "WHERE id = ? AND tenant_id = ?",
            (
                title, summary, category, visibility, published,
                latest_version_id, publisher, str(row["id"]), tenant_id,
            ),
        )
        listing_id = str(row["id"])
    else:
        listing_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugin_listings"
            "(id,tenant_id,plugin_id,title,summary,category,visibility,"
            " published,latest_version_id,publisher) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                listing_id, tenant_id, plugin_id, title, summary, category,
                visibility, published, latest_version_id, publisher,
            ),
        )
    result = get_listing(db, tenant_id, listing_id)
    assert result is not None  # 刚写入的行
    return result


def unpublish_listing(db, tenant_id: str, plugin_id: str) -> None:
    """下架：published=false（目录立即不可见、不可从市场安装）。"""
    db.execute(
        "UPDATE plugin_listings SET published = false, updated_at = now() "
        "WHERE tenant_id = ? AND plugin_id = ?",
        (tenant_id, plugin_id),
    )


# ---------------------------------------------------------------------------
# 提交与审核
# ---------------------------------------------------------------------------

def create_submission(
    db, *, tenant_id: str, plugin_id: str, version_id: str | None = None,
    note: str = "", actor: str | None = None,
) -> dict[str, Any]:
    """提交上架申请；同插件存在未终结提交时复用（避免重复排队）。"""
    existing = db.execute(
        "SELECT * FROM plugin_submissions "
        "WHERE tenant_id = ? AND plugin_id = ? "
        "  AND status IN ('submitted','in_review','approved') "
        "ORDER BY created_at DESC LIMIT 1",
        (tenant_id, plugin_id),
    ).fetchone()
    if existing:
        submission_id = str(existing["id"])
    else:
        submission_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO plugin_submissions"
            "(id,tenant_id,plugin_id,version_id,status,note) "
            "VALUES(?,?,?,?, 'submitted', ?)",
            (submission_id, tenant_id, plugin_id, version_id, note),
        )
        _log_review(db, tenant_id, submission_id, actor, "submit", note)
    row = db.execute(
        "SELECT * FROM plugin_submissions WHERE id = ?",
        (submission_id,),
    ).fetchone()
    return _submission(row)


def list_submissions(db, tenant_id: str, *, status: str = "") -> list[dict[str, Any]]:
    if status:
        rows = db.execute(
            "SELECT * FROM plugin_submissions WHERE tenant_id = ? AND status = ? "
            "ORDER BY created_at DESC LIMIT 200",
            (tenant_id, status),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM plugin_submissions WHERE tenant_id = ? "
            "ORDER BY created_at DESC LIMIT 200",
            (tenant_id,),
        ).fetchall()
    return [_submission(row) for row in rows]


def get_submission(db, tenant_id: str, submission_id: str) -> dict[str, Any] | None:
    row = db.execute(
        "SELECT * FROM plugin_submissions WHERE id = ? AND tenant_id = ?",
        (submission_id, tenant_id),
    ).fetchone()
    return _submission(row) if row else None


def submission_reviews(db, tenant_id: str, submission_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        "SELECT * FROM plugin_reviews "
        "WHERE tenant_id = ? AND submission_id = ? ORDER BY created_at",
        (tenant_id, submission_id),
    ).fetchall()
    return [_review(row) for row in rows]


def _transition(db, tenant_id: str, submission: Mapping[str, Any],
                to_status: str, actor: str | None, action: str,
                note: str = "", *, decided: bool = False) -> dict[str, Any]:
    sql = (
        "UPDATE plugin_submissions SET status=?, updated_at=now()"
        + (", decided_by=?, decided_at=now()" if decided else "")
        + " WHERE id = ? AND tenant_id = ?"
    )
    params: tuple[Any, ...]
    if decided:
        params = (to_status, _uuid_or_none(actor), submission["id"], tenant_id)
    else:
        params = (to_status, submission["id"], tenant_id)
    db.execute(sql, params)
    _log_review(db, tenant_id, str(submission["id"]), actor, action, note)
    row = db.execute(
        "SELECT * FROM plugin_submissions WHERE id = ?",
        (submission["id"],),
    ).fetchone()
    return _submission(row)


def decide_submission(
    db, *, tenant_id: str, submission_id: str, decision: str,
    actor: str | None = None, note: str = "",
) -> dict[str, Any]:
    """approved / rejected；对已处于目标状态的提交幂等返回。"""
    if decision not in ("approved", "rejected"):
        raise MarketplaceError(f"unsupported decision: {decision}")
    submission = get_submission(db, tenant_id, submission_id)
    if not submission:
        raise MarketplaceError("submission not found", status=404)
    if submission["status"] == decision:
        return submission                      # 幂等：重复同一决策
    if submission["status"] not in DECIDABLE:
        raise MarketplaceError(
            f"submission in state {submission['status']!r} cannot be decided",
        )
    return _transition(
        db, tenant_id, submission, decision, actor,
        f"decision:{decision}", note, decided=True,
    )


def publish_submission(
    db, *, tenant_id: str, submission_id: str, actor: str | None = None,
    note: str = "", visibility: str = "tenant", category: str = "",
) -> dict[str, Any]:
    """approved → published，并把目录条目置为可见（幂等）。"""
    submission = get_submission(db, tenant_id, submission_id)
    if not submission:
        raise MarketplaceError("submission not found", status=404)
    if submission["status"] == "published":
        return submission                      # 幂等：重复发布
    if submission["status"] not in PUBLISHABLE:
        raise MarketplaceError(
            f"submission in state {submission['status']!r} cannot be published",
        )

    plugin = db.execute(
        "SELECT key, name, description FROM plugins "
        "WHERE id = ? AND tenant_id = ?",
        (submission["plugin_id"], tenant_id),
    ).fetchone()
    if not plugin:
        raise MarketplaceError("plugin not found", status=404)

    version = None
    if submission["version_id"]:
        version = db.execute(
            "SELECT version FROM plugin_versions WHERE id = ? AND tenant_id = ?",
            (submission["version_id"], tenant_id),
        ).fetchone()
    if version is None:
        version = db.execute(
            "SELECT version FROM plugin_versions "
            "WHERE tenant_id = ? AND plugin_id = ? AND status = 'installed' "
            "ORDER BY created_at DESC LIMIT 1",
            (tenant_id, submission["plugin_id"]),
        ).fetchone()
    if version is None:
        version = db.execute(
            "SELECT version FROM plugin_versions "
            "WHERE tenant_id = ? AND plugin_id = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (tenant_id, submission["plugin_id"]),
        ).fetchone()

    upsert_listing(
        db,
        tenant_id=tenant_id,
        plugin_id=str(submission["plugin_id"]),
        title=plugin["name"],
        summary=plugin["description"] or "",
        category=category,
        visibility=visibility,
        publisher=plugin["key"],
        latest_version_id=str(submission["version_id"])
        if submission["version_id"] else None,
        published=True,
    )
    return _transition(
        db, tenant_id, submission, "published", actor, "publish", note,
    )


def withdraw_submission(
    db, *, tenant_id: str, submission_id: str, actor: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """撤回未终结的提交；已发布则同时下架目录。"""
    submission = get_submission(db, tenant_id, submission_id)
    if not submission:
        raise MarketplaceError("submission not found", status=404)
    if submission["status"] == "withdrawn":
        return submission
    if submission["status"] not in ("submitted", "in_review", "approved"):
        raise MarketplaceError(
            f"submission in state {submission['status']!r} cannot be withdrawn",
        )
    if submission["status"] == "approved":
        unpublish_listing(db, tenant_id, str(submission["plugin_id"]))
    return _transition(
        db, tenant_id, submission, "withdrawn", actor, "withdraw", note,
    )
