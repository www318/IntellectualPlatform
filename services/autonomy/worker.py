"""Poll due Agent schedules and dispatch them through the normal Agent run API.

The worker has no tenant context. Due rows are claimed through a narrow
SECURITY DEFINER function so RLS is not weakened; the API then executes each
run with the schedule owner's service token.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time

import httpx

from services.api import identity
from services.api.database import connect, set_tenant_context
from services.api.secrets import validate_startup

logger = logging.getLogger("ipx.autonomy")


def enabled() -> bool:
    return os.getenv("IPX_AUTONOMY_ENABLED", "false").strip().lower() in {"1", "true", "yes"}


def claim_due(db, limit: int = 5) -> list[dict]:
    rows = db.execute(
        "SELECT * FROM ipx_claim_due_agent_schedules(?)", (max(1, min(limit, 50)),)
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for key in ("id", "tenant_id", "user_id", "agent_id", "knowledge_base_id"):
            item[key] = str(item[key])
        allowed_tools = item.get("allowed_tools") or []
        if isinstance(allowed_tools, str):
            try:
                allowed_tools = json.loads(allowed_tools)
            except ValueError:
                allowed_tools = []
        item["allowed_tools"] = allowed_tools
        result.append(item)
    return result


def _record(db, row: dict, run_id: str | None, error: str) -> None:
    set_tenant_context(db, row["tenant_id"])
    if run_id:
        db.execute(
            "UPDATE agent_schedules SET last_run_id=?,last_run_at=now(),last_error='',"
            "updated_at=now() WHERE id=? AND tenant_id=?",
            (run_id, row["id"], row["tenant_id"]),
        )
    else:
        db.execute(
            "UPDATE agent_schedules SET last_run_at=now(),last_error=?,updated_at=now() "
            "WHERE id=? AND tenant_id=?",
            (error[:1000], row["id"], row["tenant_id"]),
        )
    db.commit()


def _default_post(url: str, token: str, payload: dict) -> dict:
    response = httpx.post(
        url,
        json=payload,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout=60.0,
    )
    response.raise_for_status()
    return response.json()


def dispatch(db, row: dict, poster=None) -> dict:
    poster = poster or _default_post
    api_url = os.getenv("IPX_AUTONOMY_API_URL", "http://api:8000").rstrip("/")
    try:
        token, _ = identity.service_token(row["tenant_id"], row["user_id"])
        body = poster(
            f"{api_url}/api/agent/runs",
            token,
            {
                "knowledge_base_id": row["knowledge_base_id"],
                "agent_id": row["agent_id"],
                "question": row["question"],
                "allowed_tools": row.get("allowed_tools") or [],
                "max_risk_level": row.get("max_risk_level") or "CRITICAL",
                # 统一任务控制面按 schedule_id 查历史；认领时已推进 next_run_at，
                # 所以一次触发只会产生一个 Run。
                "schedule_id": row["id"],
            },
        )
        run_id = body.get("run_id") if isinstance(body, dict) else None
        _record(db, row, run_id, "")
        logger.info("schedule %s dispatched run=%s", row["name"], run_id)
        return body
    except Exception as error:  # one bad schedule must not stop the loop
        logger.warning("schedule %s dispatch failed: %s", row.get("name"), error)
        _record(db, row, None, str(error))
        return {"error": str(error)}


def run_once(limit: int = 5, db=None, poster=None) -> list[dict]:
    owned = db is None
    db = db or connect()
    try:
        return [dispatch(db, row, poster) for row in claim_due(db, limit)]
    finally:
        if owned:
            db.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="Claim and dispatch once, then exit")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if not enabled() and not args.once:
        logger.info("autonomy worker disabled (IPX_AUTONOMY_ENABLED)")
        return
    # 派发时经 identity.service_token 签名，需要 IPX_INTERNAL_HMAC_SECRET。
    # 未启用时进程不读任何密钥，所以校验放在这个早退之后。
    validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))
    tick = max(5, int(os.getenv("IPX_AUTONOMY_TICK_SECONDS", "30")))
    while True:
        results = run_once(args.limit)
        if results:
            logger.info("autonomy tick dispatched %d schedule(s)", len(results))
        if args.once:
            break
        time.sleep(tick)


if __name__ == "__main__":
    main()
