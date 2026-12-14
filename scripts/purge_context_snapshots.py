"""清理到期上下文快照正文，保留元信息。

快照的正文有独立保留期（``content_retained_until``）。到期后仍要能解释
「当时放了多少、为什么省略」，但不能恢复原文，因此只把 ``content`` 置空，
不删行、不改 ``content_hash``。默认 dry-run。

清理跨租户执行：这里的连接不带租户上下文（``connect()``），V152 给
``context_snapshot_items`` 开了 FORCE RLS 之后，以 ipx_app 身份直接读写会
静默变成 0 行。真正的读写在 V152 的 SECURITY DEFINER 函数
``ipx_purge_expired_context_snapshot_contents`` 里，由迁移用户执行。

用法::

    python -m scripts.purge_context_snapshots            # 只统计
    python -m scripts.purge_context_snapshots --apply    # 执行清理
"""
from __future__ import annotations

import argparse

from services.api.database import connect
from services.context_engine.snapshots import purge_expired_contents


def main() -> int:
    parser = argparse.ArgumentParser(description="Purge expired context snapshot bodies")
    parser.add_argument("--apply", action="store_true", help="really clear expired bodies")
    args = parser.parse_args()

    db = connect()
    try:
        result = purge_expired_contents(db, apply=args.apply)
    finally:
        db.close()
    mode = "purged" if args.apply else "dry-run"
    print(f"{mode}: expired={result['expired']} purged={result['purged']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
