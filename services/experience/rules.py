"""E2E-06-02a：确定性经验规则。

输入是 ``experience_events`` 里的**已发生事实**（终态事件 + 统计摘要），输出是
可追溯的 ``Lesson``（经验候选的中间形态）。这一层**不调用模型**，理由是：

* 成功/失败/恢复/约束这类结论必须能被规则复算，不能靠模型"感觉"；
* 事实先由代码确定，后续阶段（06-02b 持久化、06-03 治理）才允许 LLM 只做归纳
  措辞，不允许它决定一条经验是否成立；
* 规则可测试：给定事件序列，输出必须逐字稳定。

约束：
* 只使用 payload 里的 ID、状态与计数；不读取 Prompt、Diff、文件内容；
* 每条 Lesson 都带 ``sources``（去重键）与 ``evidence``（计数），保证可回溯；
* 不产生任何权限语义（工具授权、审批规则不在这里生成）。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable

#: 经验类型。前四类对应审计里缺失的 failure / constraint / procedural 语义。
SUCCESS_PATH = "success_path"
FAILURE_CAUSE = "failure_cause"
RECOVERY_METHOD = "recovery_method"
CONSTRAINT_CANDIDATE = "constraint_candidate"
PROCEDURE_CANDIDATE = "procedure_candidate"

LESSON_KINDS = (
    SUCCESS_PATH,
    FAILURE_CAUSE,
    RECOVERY_METHOD,
    CONSTRAINT_CANDIDATE,
    PROCEDURE_CANDIDATE,
)


@dataclass(frozen=True)
class Lesson:
    """一条规则结论；``sources`` + ``evidence`` 构成可审计依据。"""

    kind: str
    title: str
    detail: str
    confidence: float
    sources: tuple[str, ...]
    evidence: dict[str, Any] = field(default_factory=dict)
    project_id: str | None = None
    session_id: str | None = None
    worktree_id: str | None = None
    actor_user_id: str | None = None
    fingerprint: str = ""

    def with_fingerprint(self) -> "Lesson":
        payload = json.dumps(
            {
                "kind": self.kind,
                "title": self.title,
                "sources": sorted(self.sources),
                "session": self.session_id,
            },
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        fingerprint = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        return Lesson(
            kind=self.kind,
            title=self.title,
            detail=self.detail,
            confidence=self.confidence,
            sources=self.sources,
            evidence=self.evidence,
            project_id=self.project_id,
            session_id=self.session_id,
            worktree_id=self.worktree_id,
            actor_user_id=self.actor_user_id,
            fingerprint=fingerprint,
        )


def _event_name(item: dict[str, Any]) -> str:
    return str(item.get("event") or "")


def _summary(item: dict[str, Any]) -> dict[str, Any]:
    value = item.get("summary")
    return value if isinstance(value, dict) else {}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _key(item: dict[str, Any]) -> str:
    return str(
        item.get("dedupe_key")
        or f"{item.get('source_type')}:{item.get('source_id')}:{item.get('event')}"
    )


def _sorted(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        events,
        key=lambda item: (str(item.get("occurred_at") or ""), _key(item)),
    )


def latest_by_name(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """同名终态只保留最新一条（例如同一 commit 的多次 CI）。"""
    result: dict[str, dict[str, Any]] = {}
    for item in _sorted(events):
        name = _event_name(item)
        if not name:
            continue
        result[name] = item
    return result


def _pick(
    index: dict[str, dict[str, Any]], *names: str
) -> tuple[str, dict[str, Any] | None]:
    """同一语义的互斥终态里取时间最新的一条（例如 CI 失败后又通过）。"""
    candidates = [(name, index[name]) for name in names if name in index]
    if not candidates:
        return "", None
    return max(
        candidates,
        key=lambda pair: (str(pair[1].get("occurred_at") or ""), pair[0]),
    )


def _lesson(
    *,
    kind: str,
    title: str,
    detail: str,
    confidence: float,
    sources: Iterable[dict[str, Any]],
    evidence: dict[str, Any],
    anchor: dict[str, Any],
) -> Lesson:
    return Lesson(
        kind=kind,
        title=title,
        detail=detail,
        confidence=confidence,
        sources=tuple(sorted({_key(item) for item in sources})),
        evidence=evidence,
        project_id=anchor.get("project_id"),
        session_id=anchor.get("session_id"),
        worktree_id=anchor.get("worktree_id"),
        actor_user_id=anchor.get("actor_user_id"),
    ).with_fingerprint()


def _delivery_lessons(index: dict[str, dict[str, Any]]) -> list[Lesson]:
    lessons: list[Lesson] = []
    apply_name, apply_event = _pick(index, "delivery.applied", "delivery.apply_failed")
    applied = apply_event if apply_name == "delivery.applied" else None
    apply_failed = apply_event if apply_name == "delivery.apply_failed" else None
    committed = index.get("delivery.committed")
    ci_name, ci_event = _pick(index, "delivery.ci_verified", "delivery.ci_failed")
    ci_ok = ci_event if ci_name == "delivery.ci_verified" else None
    ci_failed = ci_event if ci_name == "delivery.ci_failed" else None
    merged = index.get("delivery.merged")

    if applied is not None:
        summary = _summary(applied)
        lessons.append(
            _lesson(
                kind=SUCCESS_PATH,
                title="受控 Apply 成功条件",
                detail=(
                    f"{_int(summary.get('files'))} 个文件按计划写入，"
                    f"applied={_int(summary.get('applied'))}，"
                    f"already_applied={_int(summary.get('already_applied'))}；"
                    "前提是授权仍是最新一条且门禁指纹未漂移"
                ),
                confidence=0.85,
                sources=[applied],
                evidence={
                    "applied": _int(summary.get("applied")),
                    "files": _int(summary.get("files")),
                },
                anchor=applied,
            )
        )

    if apply_failed is not None:
        summary = _summary(apply_failed)
        lessons.append(
            _lesson(
                kind=FAILURE_CAUSE,
                title="Apply 未能完整落盘",
                detail=(
                    f"{_int(summary.get('files'))} 个文件中 applied="
                    f"{_int(summary.get('applied'))}、failed={_int(summary.get('failed'))}；"
                    "失败通常来自 hunk 不匹配、目标内容变化或 files_scope 拒绝"
                ),
                confidence=0.95,
                sources=[apply_failed],
                evidence={
                    "failed": _int(summary.get("failed")),
                    "files": _int(summary.get("files")),
                },
                anchor=apply_failed,
            )
        )

    if committed is not None and _summary(committed).get("parent_matches_expected") is False:
        lessons.append(
            _lesson(
                kind=FAILURE_CAUSE,
                title="Commit 基线漂移",
                detail="提交的 parent 与预期基线不一致，说明 Worktree 在计划之后被改动",
                confidence=0.9,
                sources=[committed],
                evidence={"file_count": _int(_summary(committed).get("file_count"))},
                anchor=committed,
            )
        )

    if ci_failed is not None:
        summary = _summary(ci_failed)
        lessons.append(
            _lesson(
                kind=FAILURE_CAUSE,
                title="本地 CI 阻断交付",
                detail=(
                    f"{_int(summary.get('checks'))} 项校验中 {_int(summary.get('failed'))} 项失败："
                    "提交后的文件内容与 Apply 计划的 afterSha256 不一致，Merge 被拒绝"
                ),
                confidence=0.95,
                sources=[ci_failed],
                evidence={
                    "checks": _int(summary.get("checks")),
                    "failed": _int(summary.get("failed")),
                },
                anchor=ci_failed,
            )
        )

    if ci_ok is not None:
        summary = _summary(ci_ok)
        lessons.append(
            _lesson(
                kind=SUCCESS_PATH,
                title="本地 CI 通过判据",
                detail=(
                    f"逐文件比对 {_int(summary.get('checks'))} 项，"
                    "全部与计划哈希一致后才允许 Merge"
                ),
                confidence=0.9,
                sources=[ci_ok],
                evidence={"checks": _int(summary.get("checks"))},
                anchor=ci_ok,
            )
        )

    if merged is not None:
        summary = _summary(merged)
        lessons.append(
            _lesson(
                kind=SUCCESS_PATH,
                title="受控合并成功",
                detail=(
                    f"使用 --no-ff 把 {summary.get('source_branch')} 合并到 "
                    f"{summary.get('target_branch')}；合并前必须引用一条 verified 的 CI 记录"
                ),
                confidence=0.9,
                sources=[item for item in (committed, ci_ok, merged) if item is not None],
                evidence={
                    "target_branch": summary.get("target_branch"),
                    "source_branch": summary.get("source_branch"),
                },
                anchor=merged,
            )
        )

    if (
        applied is not None
        and committed is not None
        and ci_ok is not None
        and merged is not None
    ):
        lessons.append(
            _lesson(
                kind=PROCEDURE_CANDIDATE,
                title="受控交付操作流程",
                detail=(
                    "1) 确认授权仍为最新且门禁指纹一致；2) 生成 Apply 计划并核对 planHash；"
                    "3) 执行 Apply；4) 以同一 Apply 提交 Commit；5) 运行本地 CI；"
                    "6) 引用 verified CI 执行 --no-ff Merge；7) 记录审计与清理"
                ),
                confidence=0.85,
                sources=[applied, committed, ci_ok, merged],
                evidence={"steps": 7},
                anchor=merged,
            )
        )
    return lessons


def _recovery_lessons(index: dict[str, dict[str, Any]]) -> list[Lesson]:
    name, recovered = _pick(
        index,
        "delivery.recovery_succeeded",
        "delivery.recovery_partial",
        "delivery.recovery_failed",
    )
    if recovered is None:
        return []

    summary = _summary(recovered)
    if name == "delivery.recovery_succeeded":
        return [
            _lesson(
                kind=RECOVERY_METHOD,
                title="未提交 Apply 的回滚方法",
                detail=(
                    f"kind={summary.get('kind')}：modified 用备份还原、added 直接删除，"
                    f"处理 {_int(summary.get('files'))} 个文件后回读校验一致"
                ),
                confidence=0.9,
                sources=[recovered],
                evidence={
                    "modified": _int(summary.get("modified")),
                    "added": _int(summary.get("added")),
                },
                anchor=recovered,
            )
        ]

    if summary.get("blocked") is True:
        return [
            _lesson(
                kind=CONSTRAINT_CANDIDATE,
                title="恢复前必须先做全量预检",
                detail=(
                    "预检要求：路径在 files_scope 内、modified 有备份且当前内容等于 "
                    "Apply 的 afterSha256；任一不满足时不得写入任何文件"
                ),
                confidence=0.95,
                sources=[recovered],
                evidence={
                    "codes": summary.get("codes") or [],
                    "conflicts": _int(summary.get("conflicts")),
                },
                anchor=recovered,
            )
        ]

    status = "partial" if name == "delivery.recovery_partial" else "failed"
    return [
        _lesson(
            kind=FAILURE_CAUSE,
            title="恢复没有完全生效",
            detail=(
                f"恢复结果 {status}：{_int(summary.get('failed'))} 个文件未通过回读校验，"
                "需要按文件结果继续处理"
            ),
            confidence=0.9,
            sources=[recovered],
            evidence={"failed": _int(summary.get("failed"))},
            anchor=recovered,
        )
    ]


def _cleanup_lessons(index: dict[str, dict[str, Any]]) -> list[Lesson]:
    name, cleanup = _pick(
        index,
        "delivery.cleanup_completed",
        "delivery.cleanup_partial",
        "delivery.cleanup_failed",
    )
    if cleanup is None:
        return []

    summary = _summary(cleanup)
    if name == "delivery.cleanup_completed":
        return [
            _lesson(
                kind=CONSTRAINT_CANDIDATE,
                title="已合并 Worktree 的清理方式",
                detail=(
                    "目录与分支都可释放：先 worktree remove，再 branch -d"
                    "（未合并时 -d 会失败）"
                ),
                confidence=0.9,
                sources=[cleanup],
                evidence={"path_removed": True, "branch_removed": True},
                anchor=cleanup,
            )
        ]
    if name == "delivery.cleanup_partial":
        return [
            _lesson(
                kind=CONSTRAINT_CANDIDATE,
                title="未合并分支必须保留",
                detail=(
                    "目录可以移除，但未合并分支不得强制删除；"
                    "清理结果记为 partial 并保留失败原因"
                ),
                confidence=0.95,
                sources=[cleanup],
                evidence={
                    "path_removed": summary.get("path_removed"),
                    "branch_removed": summary.get("branch_removed"),
                },
                anchor=cleanup,
            )
        ]
    return [
        _lesson(
            kind=FAILURE_CAUSE,
            title="Worktree 清理失败",
            detail="目录移除未确认；需要人工确认占用状态后重试，不得强删用户内容",
            confidence=0.9,
            sources=[cleanup],
            evidence={"path_removed": summary.get("path_removed")},
            anchor=cleanup,
        )
    ]


def _review_lessons(index: dict[str, dict[str, Any]]) -> list[Lesson]:
    name, review = _pick(index, "review.completed", "review.failed")
    if review is None:
        return []
    if name == "review.failed":
        return [
            _lesson(
                kind=FAILURE_CAUSE,
                title="审查流程失败",
                detail="会话以 failed 结束，不能作为交付依据；需重跑或修复编排后重试",
                confidence=0.95,
                sources=[review],
                evidence={"status": "failed"},
                anchor=review,
            )
        ]

    summary = _summary(review)
    findings = _int(summary.get("findings"))
    severity = summary.get("severity") if isinstance(summary.get("severity"), dict) else {}
    blocking = _int(severity.get("CRITICAL")) + _int(severity.get("HIGH"))
    if findings == 0:
        return [
            _lesson(
                kind=SUCCESS_PATH,
                title="审查未发现问题",
                detail=(
                    f"{_int(summary.get('files'))} 个文件经 "
                    f"{_int(summary.get('agent_count'))} 个 Agent 审查后没有 Finding；"
                    "注意这不等于代码正确，仍需 CI 与测试"
                ),
                confidence=0.6,
                sources=[review],
                evidence={"files": _int(summary.get("files")), "findings": 0},
                anchor=review,
            )
        ]
    return [
        _lesson(
            kind=FAILURE_CAUSE if blocking else SUCCESS_PATH,
            title="审查发现需要处理的问题" if blocking else "审查发现非阻断问题",
            detail=(
                f"共 {findings} 个 Finding，其中 CRITICAL/HIGH {blocking} 个；"
                "阻断级 Finding 在验证通过前不允许交付"
            ),
            confidence=0.9 if blocking else 0.7,
            sources=[review],
            evidence={
                "findings": findings,
                "blocking": blocking,
                "conflicts": _int(summary.get("conflicts")),
            },
            anchor=review,
        )
    ]


def evaluate_chain(events: Iterable[dict[str, Any]]) -> list[Lesson]:
    """对**同一条链路**的事件计算经验；输入应共享 project/session。"""
    index = latest_by_name(_sorted(events))
    lessons = [
        *_delivery_lessons(index),
        *_recovery_lessons(index),
        *_cleanup_lessons(index),
        *_review_lessons(index),
    ]
    return sorted(lessons, key=lambda item: (item.kind, item.title))
