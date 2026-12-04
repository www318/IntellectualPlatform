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

function useAsync<T>(
  fetcher: () => Promise<T>,
  deps: unknown[],
  enabled = true,
): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState("");
  const requestId = useRef(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;
  const depsKey = JSON.stringify(deps);

  const reload = useCallback(async () => {
    if (!enabled) return;
    const id = ++requestId.current;
    setLoading(true);
    setError("");
    try {
      const next = await fetcherRef.current();
      if (id === requestId.current) setData(next);
    } catch (cause) {
      if (id === requestId.current) {
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    } finally {
      if (id === requestId.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [depsKey, enabled]);

  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }
    void reload();
  }, [reload, enabled]);

  return { data, loading, error, reload };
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
