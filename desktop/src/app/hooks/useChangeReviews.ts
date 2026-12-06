/**
 * Change Review 数据 Hooks（B3-07-01）。
 *
 * 桌面端现有约定（见 `useCapabilities.ts`）：不用 TanStack Query，改用
 * `useState + useEffect + requestId` 守卫的轻量 Hook；失败时保留上一次
 * 数据，`reload` 供页面重试。API 客户端自带认证与租户上下文，Hook
 * 不再处理令牌。
 */
import { useCallback, useEffect, useRef, useState } from "react";

import {
  getChangeReviewCosts,
  getChangeReviewDigest,
  getChangeReviewSession,
  getConflictDetail,
  getDecisionDetail,
  getDeliveryAudit,
  getDeliveryGate,
  getHumanReview,
  getHumanReviewHistory,
  getReviewReport,
  getSessionDiff,
  listChangeReviewAgents,
  listChangeReviewConflicts,
  listChangeReviewFindings,
  listChangeReviewSessions,
  listDecisionRuns,
  listDecisions,
  listDeliveryApplies,
  listDeliveryAuthorizations,
  listDeliveryCommits,
  listHumanReviews,
  type ChangeReviewAgent,
  type ChangeReviewDigest,
  type ChangeReviewFinding,
  type ChangeReviewSession,
  type ConflictDetailResponse,
  type ConflictGroup,
  type DecisionDetailResponse,
  type DecisionRecord,
  type DecisionRunSummary,
  type DeliveryApplyHistory,
  type DeliveryAudit,
  type DeliveryAuthorizationHistory,
  type DeliveryCommitHistory,
  type DeliveryGate,
  type ReviewDetailResponse,
  type ReviewHistoryEntry,
  type ReviewAuditEntry,
  type ReviewAssignment,
  type HumanDecision,
  type ReviewQueueResponse,
  type ReviewReport,
  type SessionCosts,
  type SessionDiff,
} from "../change-reviews-api";

export interface AsyncState<T> {
  data: T | null;
  loading: boolean;
  error: string;
  reload: () => Promise<void>;
}

interface Snapshot<T> {
  key: string;
  data: T | null;
  loading: boolean;
  error: string;
}

function useAsync<T>(
  fetcher: () => Promise<T>,
  deps: unknown[],
  enabled = true,
): AsyncState<T> {
  const requestId = useRef(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const depsKey = JSON.stringify(deps);
  // 快照与参数键绑定：键变化后旧快照立即失效，避免新会话 / 新审核任务
  // 在加载期间显示上一个键的数据（例如用旧版本号提交新任务）。
  const [snapshot, setSnapshot] = useState<Snapshot<T>>({
    key: depsKey,
    data: null,
    loading: enabled,
    error: "",
  });

  const reload = useCallback(async () => {
    if (!enabled) return;
    const id = ++requestId.current;
    setSnapshot((prev) => ({
      key: depsKey,
      data: prev.key === depsKey ? prev.data : null,
      loading: true,
      error: "",
    }));
    try {
      const next = await fetcherRef.current();
      if (id === requestId.current) {
        setSnapshot({ key: depsKey, data: next, loading: false, error: "" });
      }
    } catch (cause) {
      if (id === requestId.current) {
        setSnapshot((prev) => ({
          key: depsKey,
          data: prev.key === depsKey ? prev.data : null,
          loading: false,
          error: cause instanceof Error ? cause.message : String(cause),
        }));
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [depsKey, enabled]);

  useEffect(() => {
    if (!enabled) return;
    void reload();
  }, [reload, enabled]);

  // 参数键已经变化但 effect 尚未执行时，也按「加载中、无数据」处理，
  // 不把上一组参数的数据渲染到新上下文里。
  const current =
    snapshot.key === depsKey
      ? snapshot
      : { key: depsKey, data: null, loading: enabled, error: "" };

  return {
    data: current.data,
    loading: enabled ? current.loading : false,
    error: current.error,
    reload,
  };
}

export function useChangeReviewSessions(): AsyncState<ChangeReviewSession[]> {
  return useAsync(() => listChangeReviewSessions(), []);
}

export interface SessionDetailData {
  session: ChangeReviewSession;
  agents: ChangeReviewAgent[];
  findings: ChangeReviewFinding[];
  conflicts: ConflictGroup[];
  costs: SessionCosts;
}

export function useChangeReviewSession(sessionId: string | null): AsyncState<SessionDetailData> {
  return useAsync(async () => {
    if (!sessionId) throw new Error("缺少 Session ID");
    const [session, agents, findings, conflicts, costs] = await Promise.all([
      getChangeReviewSession(sessionId),
      listChangeReviewAgents(sessionId),
      listChangeReviewFindings(sessionId),
      listChangeReviewConflicts(sessionId),
      getChangeReviewCosts(sessionId),
    ]);
    return { session, agents, findings, conflicts, costs };
  }, [sessionId]);
}

export function useChangeReviewDigest(): AsyncState<ChangeReviewDigest> {
  return useAsync(() => getChangeReviewDigest(), []);
}

export function useConflictDetail(
  sessionId: string | null,
  conflictId: string | null,
): AsyncState<ConflictDetailResponse> {
  return useAsync(
    async () => {
      if (!sessionId || !conflictId) throw new Error("缺少 Session ID 或 Conflict ID");
      return getConflictDetail(sessionId, conflictId);
    },
    [sessionId, conflictId],
    Boolean(sessionId && conflictId),
  );
}

export function useHumanReviewQueue(
  sessionId: string | null,
  status: string,
): AsyncState<ReviewQueueResponse> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return listHumanReviews(sessionId, { status: status === "ALL" ? undefined : status, limit: 100 });
    },
    [sessionId, status],
    Boolean(sessionId),
  );
}

export function useHumanReviewDetail(
  sessionId: string | null,
  assignmentId: string | null,
): AsyncState<ReviewDetailResponse> {
  return useAsync(
    async () => {
      if (!sessionId || !assignmentId) throw new Error("缺少 Session ID 或 Assignment ID");
      return getHumanReview(sessionId, assignmentId);
    },
    [sessionId, assignmentId],
    Boolean(sessionId && assignmentId),
  );
}

export function useSessionDiff(sessionId: string | null): AsyncState<SessionDiff> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return getSessionDiff(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export function useDecisionRuns(sessionId: string | null): AsyncState<DecisionRunSummary[]> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return listDecisionRuns(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export function useDecisionList(
  sessionId: string | null,
  decisionRunId: string | null,
): AsyncState<DecisionRecord[]> {
  return useAsync(
    async () => {
      if (!sessionId || !decisionRunId) throw new Error("缺少 Session ID 或 Decision Run ID");
      return listDecisions(sessionId, decisionRunId);
    },
    [sessionId, decisionRunId],
    Boolean(sessionId && decisionRunId),
  );
}

export function useDecisionDetail(
  sessionId: string | null,
  decisionId: string | null,
): AsyncState<DecisionDetailResponse> {
  return useAsync(async () => {
    if (!sessionId || !decisionId) throw new Error("缺少 Session ID 或 Decision ID");
    return getDecisionDetail(sessionId, decisionId);
  }, [sessionId, decisionId]);
}

export function useReviewReport(sessionId: string | null): AsyncState<ReviewReport> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return getReviewReport(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export interface HumanReviewHistoryData {
  assignment: ReviewAssignment;
  humanDecisions: HumanDecision[];
  history: ReviewHistoryEntry[];
  audit: ReviewAuditEntry[];
}

/** 审核历史独立读取：来自后端审计数据，不由前端本地拼装。 */
export function useHumanReviewHistory(
  sessionId: string | null,
  assignmentId: string | null,
): AsyncState<HumanReviewHistoryData> {
  return useAsync(
    async () => {
      if (!sessionId || !assignmentId) throw new Error("缺少 Session ID 或 Assignment ID");
      return getHumanReviewHistory(sessionId, assignmentId);
    },
    [sessionId, assignmentId],
    Boolean(sessionId && assignmentId),
  );
}

/* ------------------------------------------------------------------ *
 * 受控交付：每次读取都来自服务端记录；UI 不缓存「已放行」的本地结论。
 * ------------------------------------------------------------------ */

export function useDeliveryGate(sessionId: string | null): AsyncState<DeliveryGate> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return getDeliveryGate(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export function useDeliveryAuthorizations(
  sessionId: string | null,
): AsyncState<DeliveryAuthorizationHistory> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return listDeliveryAuthorizations(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export function useDeliveryApplies(
  sessionId: string | null,
): AsyncState<DeliveryApplyHistory> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return listDeliveryApplies(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export function useDeliveryCommits(
  sessionId: string | null,
): AsyncState<DeliveryCommitHistory> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return listDeliveryCommits(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}

export function useDeliveryAudit(sessionId: string | null): AsyncState<DeliveryAudit> {
  return useAsync(
    async () => {
      if (!sessionId) throw new Error("缺少 Session ID");
      return getDeliveryAudit(sessionId);
    },
    [sessionId],
    Boolean(sessionId),
  );
}
