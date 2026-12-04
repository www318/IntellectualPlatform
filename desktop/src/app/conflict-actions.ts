/**
 * 冲突人工裁决的前端规则。
 *
 * 服务端是最终判定方：这里只做「提交前不发出必然失败的请求」和「给出一致的
 * 提示文案」。动作与状态的对应关系严格照 `services/change_review/conflict_arbiter.py`：
 * - `resolved` 的冲突组只允许 REOPEN；
 * - 非 `resolved`（open / escalated）只允许四种裁决动作，REOPEN 会被 422 拒绝。
 */
import type { ConflictArbitrationAction } from "./change-reviews-api";

export const CONFLICT_GROUP_RESOLVED = "resolved";

const RESOLVED_ACTIONS: readonly ConflictArbitrationAction[] = ["REOPEN"];
const OPEN_ACTIONS: readonly ConflictArbitrationAction[] = [
  "KEEP_MEMBER",
  "KEEP_ALL",
  "REJECT_ALL",
  "ESCALATE",
];

export function isConflictResolved(status: string): boolean {
  return status.trim().toLowerCase() === CONFLICT_GROUP_RESOLVED;
}

export function allowedConflictActions(status: string): ConflictArbitrationAction[] {
  return [...(isConflictResolved(status) ? RESOLVED_ACTIONS : OPEN_ACTIONS)];
}

export interface ArbitrationDraft {
  status: string;
  action: ConflictArbitrationAction;
  rationale: string;
  canonicalFindingId: string;
  memberFindingIds: string[];
}

/** 返回首个校验错误；通过时返回 null。 */
export function validateArbitration(draft: ArbitrationDraft): string | null {
  if (!allowedConflictActions(draft.status).includes(draft.action)) {
    return isConflictResolved(draft.status)
      ? "该冲突组已终结，只能提交 REOPEN"
      : "该冲突组尚未终结，不能提交 REOPEN";
  }
  const rationale = draft.rationale.trim();
  if (!rationale) return "裁决理由不能为空";
  if (rationale.length > 2000) return "裁决理由不能超过 2000 字";
  if (draft.action === "KEEP_MEMBER") {
    if (!draft.canonicalFindingId) return "保留该成员时必须选择一个成员 Finding";
    if (!draft.memberFindingIds.includes(draft.canonicalFindingId)) {
      return "规范 Finding 必须是该冲突组的成员";
    }
  } else if (draft.canonicalFindingId) {
    return "只有「保留该成员」才能指定规范 Finding";
  }
  return null;
}
