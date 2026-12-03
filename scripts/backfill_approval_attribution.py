"""一次性归因：把“审批即终点”时期的历史运行标注出来。

旧语义下，``finish_approval`` 直接把运行写成 completed，并把该次工具结果
（``result_to_answer``）当作整次运行的答案。新语义下审批是恢复点，完成答案是
主循环合成的。两者可以区分：

* 旧运行：``resume_count=0``，且 ``answer`` 恰好等于被批准调用的结果文本
* 新运行：恢复后 ``resume_count>0``，答案是模型根据全部步骤合成的

脚本给命中的历史运行补一条 ``agent.run.attribution.backfill`` 审计，让后续查询
能区分“审批终止的旧运行”。默认 dry-run，``--apply`` 才写入；``dedupe_key``
保证重复执行只写一条。

用法::

    python -m scripts.backfill_approval_attribution            # 只看命中
    python -m scripts.backfill_approval_attribution --apply    # 写入归因
"""
from __future__ import annotations

import argparse
import json

from services.agent_runtime.execution import result_to_answer
from services.api.audit_log import record_event
from services.api.database import connect

ACTION = "agent.run.attribution.backfill"

QUERY = (
    "SELECT a.id AS approval_id, e.id AS execution_id, e.run_id, e.result_json, r.answer "
    "FROM tool_approvals a "
    "JOIN tool_executions e ON e.id=a.execution_id AND e.tenant_id=a.tenant_id "
    "JOIN agent_runs r ON r.id=e.run_id AND r.tenant_id=e.tenant_id "
    "WHERE a.tenant_id=? AND a.status='approved' AND r.status='completed' "
    "AND r.resume_count=0 AND e.result_json IS NOT NULL "
    "ORDER BY a.resolved_at DESC NULLS LAST"
)


def tenant_ids() -> list[str]:
    with connect() as admin:
        return [str(row["id"]) for row in admin.execute("SELECT id FROM tenants").fetchall()]


def legacy_answer(result_json: str, answer: str) -> bool:
    try:
        result = json.loads(result_json)
    except (TypeError, ValueError):
        return False
    expected = str(result_to_answer(result))[:4000].strip()
    return bool(expected) and expected == str(answer or "").strip()


def backfill(apply: bool) -> dict[str, int]:
    totals = {"tenants": 0, "runs": 0}
    seen: set[str] = set()
    for tenant_id in tenant_ids():
        totals["tenants"] += 1
        db = connect(tenant_id)
        try:
            for row in db.execute(QUERY, (tenant_id,)).fetchall():
                run_id = str(row["run_id"])
                if run_id in seen or not legacy_answer(row["result_json"], row["answer"]):
                    continue
                seen.add(run_id)
                totals["runs"] += 1
                print(f"{tenant_id}  run={run_id}  approval={row['approval_id']}")
                if not apply:
                    continue
                record_event(
                    db,
                    tenant_id=tenant_id,
                    user_id=None,
                    action=ACTION,
                    resource_type="agent_run",
                    resource_id=run_id,
                    details={
                        "legacy_approval_terminal": True,
                        "approval_id": str(row["approval_id"]),
                        "execution_id": str(row["execution_id"]),
                        "note": "旧语义：审批活动直接完成运行，答案只对应被批准的那一次调用",
                    },
                    dedupe_key=f"approval-terminal:{row['approval_id']}",
                )
            if apply:
                db.commit()
        finally:
            db.close()
    return totals


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="写入归因审计；默认只统计")
    args = parser.parse_args()
    totals = backfill(args.apply)
    mode = "已写入" if args.apply else "dry-run（未写入）"
    print(f"\n{mode}：{totals['tenants']} 个租户，{totals['runs']} 条历史运行")


if __name__ == "__main__":
    main()
