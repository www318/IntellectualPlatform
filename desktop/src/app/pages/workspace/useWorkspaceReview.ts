import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";

import { ApiError } from "@ipx/ui-contract";

import { client } from "../../api";
import { useConfirm } from "../../confirm";
import type {
  ChangeDigestDetail,
  ChangeDigestRecord,
  ChangeReviewCoverage,
  ChangeReviewRecord,
  CodeReviewFileInput,
  CodeReviewResult,
  ModelProfile,
} from "../../../types";
import { toast } from "../../../ui";
import { nativeWorkspace, workspaceApi, type GitStatus } from "../../../workspace";
import { messageOf } from "./errors";
import {
  buildReviewInput,
  changeStatsFromRecord,
  classifyReviewFailure,
  fromChangeDigest,
  mergeReviewResults,
  planReviewBatches,
  reviewRecordToResult,
  REVIEW_MAX_TOTAL_DIFF_CHARS,
  type ReviewBatch,
  type ReviewFailure,
  type ReviewInput,
  type ReviewPhase,
} from "./review";

/** 页面侧需要提供给审阅流程的外部上下文。 */
export interface WorkspaceReviewOptions {
  /** 当前工作区根目录；切换目录后要重新读取可用模型。 */
  root: string | null;
  git: GitStatus | null;
  /** Git 快照序号：审阅期间任何刷新都会让结果过期。 */
  gitRevision: number;
  revisionRef: MutableRefObject<number>;
  /** 当前变更集的指纹，用来判断审阅范围是否已被改写。 */
  signature: string;
  openGitDiff: (path: string, mode: "head") => void;
  /** 打开审阅前收起 Git 的分组面板，让结果占满侧栏。 */
  collapseGitSections: () => void;
}

interface DigestPayload {
  branch: string;
  signature: string;
  files: CodeReviewFileInput[];
  batches: Array<{ index: number; files: CodeReviewFileInput[] }>;
}

/**
 * AI Change Digest：范围准备、模型选择、分批审阅、历史与重试。
 *
 * 准备阶段优先用 Rust 侧的 Change Collector（本地完成过滤、脱敏和分批），
 * 浏览器降级时才回退到 TS 实现。Git 状态只通过入参传入，这里不写工作区。
 */
export function useWorkspaceReview(options: WorkspaceReviewOptions) {
  const { root, git, gitRevision, revisionRef, signature, openGitDiff, collapseGitSections } = options;
  const confirm = useConfirm();

  const [open, setOpen] = useState(false);
  const [phase, setPhase] = useState<ReviewPhase>("ready");
  const [prep, setPrep] = useState<ReviewInput | null>(null);
  /** 一次请求放不下时按预算拆成的批次；空数组表示无需分批。 */
  const [batches, setBatches] = useState<ReviewBatch[]>([]);
  const [batchIndex, setBatchIndexState] = useState(0);
  /** 依次审阅全部批次时的进度；null 表示没有在批量执行。 */
  const [batchRun, setBatchRun] = useState<{ done: number; total: number } | null>(null);
  /** 批量执行后各批结果的合并视图。 */
  const [combined, setCombined] = useState<CodeReviewResult | null>(null);
  /** 用户点了「停止」：当前批次跑完后不再请求下一批。 */
  const stopRef = useRef(false);
  const [preparedAt, setPreparedAt] = useState(0);
  const [result, setResult] = useState<CodeReviewResult | null>(null);
  const [error, setError] = useState<ReviewFailure | null>(null);
  const [stale, setStale] = useState(false);
  const [models, setModels] = useState<ModelProfile[] | null>(null);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [modelId, setModelId] = useState("");

  /** 服务端快照 ID：第一次审阅前才上传，避免「准备」阶段就外发 Diff。 */
  const [digestId, setDigestId] = useState<string | null>(null);
  const [digestPayload, setDigestPayload] = useState<DigestPayload | null>(null);

  const [history, setHistory] = useState<ChangeDigestRecord[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyDetail, setHistoryDetail] = useState<ChangeDigestDetail | null>(null);
  const [historyCoverage, setHistoryCoverage] = useState<ChangeReviewCoverage | null>(null);

  /** 递增的请求令牌：切换工作区或重开审阅后，旧请求的回包必须被丢弃。 */
  const requestRef = useRef(0);

  const loadModels = useCallback(async () => {
    try {
      const list = await client.request<ModelProfile[]>("/model-profiles");
      const enabled = list.filter((profile) => profile.enabled);
      setModels(enabled);
      setModelsError(null);
      setModelId((prev) => (enabled.some((profile) => profile.id === prev) ? prev : (enabled[0]?.id ?? "")));
    } catch (cause) {
      setModels([]);
      setModelsError(messageOf(cause));
    }
  }, []);

  // 模型列表随工作区加载；切换目录后重新读取，避免沿用上一个环境的配置。
  useEffect(() => {
    if (!root) {
      setModels(null);
      setModelsError(null);
      setModelId("");
      return;
    }
    void loadModels();
  }, [root, loadModels]);

  // 审阅期间 Git 列表或 Diff 更新后，旧结果标记为过期，避免继续当成现状。
  useEffect(() => {
    if (!open || !prep) return;
    if (signature && signature !== prep.signature) setStale(true);
  }, [open, prep, signature]);

  useEffect(() => {
    if (!open || !prep) return;
    if (gitRevision !== preparedAt) setStale(true);
  }, [open, prep, gitRevision, preparedAt]);

  function failure(cause: unknown): ReviewFailure {
    if (cause instanceof ApiError) return classifyReviewFailure(cause.status, cause.message);
    return classifyReviewFailure(null, messageOf(cause));
  }

  const loadHistory = useCallback(async () => {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      setHistory(await client.request<ChangeDigestRecord[]>("/change-reviews/digests"));
    } catch (cause) {
      setHistory([]);
      setHistoryError(messageOf(cause));
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  const prepare = useCallback(async () => {
    const status = git;
    const token = (requestRef.current += 1);
    setPrep(null);
    setResult(null);
    setError(null);
    setStale(false);
    setDigestId(null);
    setDigestPayload(null);
    setHistoryDetail(null);
    setHistoryCoverage(null);
    if (!status || status.files.length === 0) {
      setPhase("failed");
      setError({
        title: "没有可审阅的变更",
        message: "当前工作区没有未提交的文件变更。",
        retry: "prepare",
      });
      return;
    }
    setPhase("preparing");
    const revision = revisionRef.current;
    try {
      let prepared: ReviewInput;
      let planned: ReviewBatch[];
      let payload: DigestPayload;
      if (nativeWorkspace) {
        // Rust 侧完成敏感过滤、内容脱敏、单文件截断和分批；前端只做字段映射。
        const digest = await workspaceApi.changeDigest();
        const rustBatches = await workspaceApi.changeDigestBatches(digest);
        const adapted = fromChangeDigest(digest, rustBatches);
        prepared = adapted.input;
        planned = adapted.batches;
        payload = {
          branch: digest.branch,
          signature: digest.signature,
          files: digest.files,
          batches: rustBatches.map((batch) => ({ index: batch.index, files: batch.files })),
        };
      } else {
        prepared = await buildReviewInput(status.branch, status.files, (path) =>
          workspaceApi.gitDiff(path, "head"),
        );
        planned = planReviewBatches(prepared);
        payload = {
          branch: prepared.branch,
          signature: prepared.signature,
          files: prepared.files,
          batches: planned.map((batch) => ({ index: batch.index, files: batch.files })),
        };
      }
      if (token !== requestRef.current) return;
      setPrep(prepared);
      setBatches(planned);
      setBatchIndexState(0);
      setCombined(null);
      setBatchRun(null);
      setDigestPayload(payload);
      setPreparedAt(revision);
      setPhase("ready");
      if (revisionRef.current !== revision) setStale(true);
    } catch (cause) {
      if (token !== requestRef.current) return;
      setError({ title: "无法读取本机变更", message: messageOf(cause), retry: "prepare" });
      setPhase("failed");
    }
  }, [git, revisionRef]);

  async function toggle() {
    if (open) {
      requestRef.current += 1;
      setOpen(false);
      if (phase === "preparing" || phase === "running") setPhase("ready");
      return;
    }
    if (!git?.files.length) {
      toast("没有可审阅的未提交变更", "info");
      return;
    }
    collapseGitSections();
    setOpen(true);
    setPrep(null);
    setBatches([]);
    setBatchIndexState(0);
    setCombined(null);
    setBatchRun(null);
    stopRef.current = false;
    setResult(null);
    setError(null);
    setStale(false);
    setPhase("preparing");
    if (models === null || modelsError) void loadModels();
    void loadHistory();
    void prepare();
  }

  /** 切换批次：上一批的结果不适用于新批次，先清掉避免误读。 */
  function setBatchIndex(next: number) {
    setBatchIndexState((current) => {
      if (current === next) return current;
      setResult(null);
      setCombined(null);
      setError(null);
      return next;
    });
  }

  const currentBatch = batches[batchIndex] ?? null;

  /** 审阅前才上传快照：确认框覆盖这次外发，失败也不会产生幽灵历史。 */
  async function ensureDigest(): Promise<string> {
    if (digestId) return digestId;
    if (!digestPayload || !prep) throw new Error("请先准备审阅范围");
    const stats = { ...prep.stats, redacted: prep.stats.redacted ?? 0 } as Record<string, number>;
    const record = await client.request<ChangeDigestRecord>("/change-reviews/digests", {
      method: "POST",
      body: {
        branch: digestPayload.branch,
        signature: digestPayload.signature,
        stats,
        files: digestPayload.files,
        batches: digestPayload.batches,
      },
    });
    setDigestId(record.id);
    void loadHistory();
    return record.id;
  }

  async function analyzeBatch(index: number, id: string): Promise<ChangeReviewRecord> {
    return client.request<ChangeReviewRecord>(
      `/change-reviews/digests/${encodeURIComponent(id)}/batches/${index + 1}/analyze`,
      { method: "POST", body: { model_profile_id: modelId } },
    );
  }

  /** 依次审阅全部批次：每批一次模型调用，失败即停，不静默跳过。 */
  async function runAll() {
    if (phase === "running" || phase === "preparing" || stale) return;
    if (!prep || batches.length === 0 || !modelId) return;
    const ok = await confirm({
      title: `依次审阅 ${batches.length} 批？`,
      body:
        `将连续调用模型 ${batches.length} 次，每批最多 ${REVIEW_MAX_TOTAL_DIFF_CHARS} 字符；` +
        "可能产生多次费用。任一批失败会立即停止，已完成的批次结果保留。",
      confirmLabel: "开始审阅全部",
    });
    if (!ok) return;
    const token = requestRef.current;
    const revision = revisionRef.current;
    stopRef.current = false;
    setPhase("running");
    setError(null);
    setResult(null);
    setCombined(null);
    setBatchRun({ done: 0, total: batches.length });
    const results: CodeReviewResult[] = [];
    try {
      const id = await ensureDigest();
      if (token !== requestRef.current) return;
      for (let index = 0; index < batches.length; index += 1) {
        if (stopRef.current) break;
        if (token !== requestRef.current) return;
        setBatchIndexState(index);
        setBatchRun({ done: index, total: batches.length });
        const reviewed = await analyzeBatch(index, id);
        if (token !== requestRef.current) return;
        const converted = reviewRecordToResult(reviewed);
        if (converted) results.push(converted);
        setBatchRun({ done: index + 1, total: batches.length });
      }
      if (results.length) {
        setResult(results[results.length - 1]);
        setCombined(mergeReviewResults(results));
        setPhase("done");
      } else {
        setPhase("ready");
      }
      if (revisionRef.current !== revision) setStale(true);
    } catch (cause) {
      if (token !== requestRef.current) return;
      if (results.length) {
        setResult(results[results.length - 1]);
        setCombined(mergeReviewResults(results));
      }
      setError(failure(cause));
      setPhase("failed");
    } finally {
      setBatchRun(null);
      stopRef.current = false;
    }
  }

  /** 只停后续批次：已发出的请求不中断，避免结果状态不明。 */
  function stopRun() {
    stopRef.current = true;
  }

  async function start() {
    if (phase === "running" || phase === "preparing" || stale) return;
    if (!prep || prep.files.length === 0) return;
    const index = Math.max(0, batchIndex);
    const batchFiles = currentBatch?.files ?? prep.files;
    if (batchFiles.length === 0) return;
    if (!modelId) {
      setError({ title: "未选择模型", message: "请先选择一个启用的 Model Profile。", retry: "start" });
      setPhase("failed");
      return;
    }
    if (result) {
      const scope = currentBatch
        ? `第 ${currentBatch.index}/${batches.length} 批的 ${batchFiles.length} 个文件`
        : `${prep.files.length} 个文件`;
      const ok = await confirm({
        title: "重新审阅？",
        body: `将再次把${scope}（+${prep.stats.additions} / −${prep.stats.deletions}）发送给模型，可能产生费用。`,
        confirmLabel: "重新审阅",
      });
      if (!ok) return;
    }
    const token = requestRef.current;
    const revision = revisionRef.current;
    setPhase("running");
    setError(null);
    setResult(null);
    // 单批审阅会覆盖旧的合并结果，否则界面会同时显示两套结论。
    setCombined(null);
    try {
      const id = await ensureDigest();
      if (token !== requestRef.current) return;
      const reviewed = await analyzeBatch(index, id);
      if (token !== requestRef.current) return;
      setResult(reviewRecordToResult(reviewed));
      setPhase("done");
      if (revisionRef.current !== revision) setStale(true);
    } catch (cause) {
      if (token !== requestRef.current) return;
      setError(failure(cause));
      setPhase("failed");
    }
  }

  /** 只重试某一批：沿用已保存的快照，不需要重新读取 Diff。 */
  async function retryBatch(index: number) {
    if (!digestId || phase === "running") return;
    const ok = await confirm({
      title: `重试第 ${index + 1} 批？`,
      body: "将再次调用模型审阅这一批，可能产生费用。",
      confirmLabel: "重试该批",
    });
    if (!ok) return;
    const token = requestRef.current;
    setBatchIndexState(index);
    setPhase("running");
    setError(null);
    try {
      const reviewed = await analyzeBatch(index, digestId);
      if (token !== requestRef.current) return;
      setResult(reviewRecordToResult(reviewed));
      setPhase("done");
    } catch (cause) {
      if (token !== requestRef.current) return;
      setError(failure(cause));
      setPhase("failed");
    }
  }

  /** 打开历史：用服务端的快照和结果还原审阅范围、批次与合并视图。 */
  async function openHistory(entry: ChangeDigestRecord) {
    const token = requestRef.current;
    try {
      const detail = await client.request<ChangeDigestDetail>(
        `/change-reviews/digests/${encodeURIComponent(entry.id)}`,
      );
      if (token !== requestRef.current) return;
      const adapted = fromChangeDigest(
        {
          files: detail.digest.files,
          stats: changeStatsFromRecord(detail),
          signature: detail.signature,
          branch: detail.branch,
        },
        detail.digest.batches,
      );
      setHistoryDetail(detail);
      setHistoryCoverage(detail.coverage);
      setDigestId(detail.id);
      setDigestPayload({
        branch: detail.branch,
        signature: detail.signature,
        files: detail.digest.files,
        batches: detail.digest.batches.map((batch) => ({ index: batch.index, files: batch.files })),
      });
      setPrep(adapted.input);
      setBatches(adapted.batches);
      setBatchIndexState(0);
      setPreparedAt(gitRevision);
      const results = detail.reviews
        .map(reviewRecordToResult)
        .filter((item): item is CodeReviewResult => item !== null);
      setResult(results[results.length - 1] ?? null);
      setCombined(results.length > 1 ? mergeReviewResults(results) : null);
      setStale(false);
      setError(null);
      setPhase("done");
    } catch (cause) {
      setHistoryError(messageOf(cause));
    }
  }

  /** 重试历史中的失败批次，刷新详情与覆盖率。 */
  async function retryHistory(review: ChangeReviewRecord) {
    if (!modelId || phase === "running") return;
    const ok = await confirm({
      title: `重试历史第 ${review.batchIndex} 批？`,
      body: "将再次调用模型审阅这一批，可能产生费用。",
      confirmLabel: "重试审阅",
    });
    if (!ok) return;
    try {
      await client.request<ChangeReviewRecord>(
        `/change-reviews/reviews/${encodeURIComponent(review.id)}/retry`,
        { method: "POST", body: { model_profile_id: modelId } },
      );
      const detail = await client.request<ChangeDigestDetail>(
        `/change-reviews/digests/${encodeURIComponent(review.digestId)}`,
      );
      setHistoryDetail(detail);
      setHistoryCoverage(detail.coverage);
      const results = detail.reviews
        .map(reviewRecordToResult)
        .filter((item): item is CodeReviewResult => item !== null);
      setResult(results[results.length - 1] ?? null);
      setCombined(results.length > 1 ? mergeReviewResults(results) : null);
      setPhase("done");
      void loadHistory();
    } catch (cause) {
      setError(failure(cause));
      setPhase("failed");
    }
  }

  /** 删除一条历史快照及其审阅记录。 */
  async function deleteHistory(entry: ChangeDigestRecord) {
    try {
      await client.request<{ deleted: boolean }>(
        `/change-reviews/digests/${encodeURIComponent(entry.id)}`,
        { method: "DELETE" },
      );
      if (historyDetail?.id === entry.id) {
        setHistoryDetail(null);
        setHistoryCoverage(null);
        setDigestId(null);
      }
      await loadHistory();
    } catch (cause) {
      setHistoryError(messageOf(cause));
    }
  }

  function openFile(path: string) {
    const file = git?.files.find((item) => item.path === path);
    if (!file) {
      toast("该文件已不在当前变更中", "info");
      return;
    }
    openGitDiff(path, "head");
  }

  /** 切换或关闭工作区时复位：旧范围与旧结果都不能带进新目录。 */
  function reset() {
    requestRef.current += 1;
    setOpen(false);
    setPrep(null);
    setBatches([]);
    setBatchIndexState(0);
    setBatchRun(null);
    setCombined(null);
    stopRef.current = false;
    setResult(null);
    setError(null);
    setStale(false);
    setPhase("ready");
    setDigestId(null);
    setDigestPayload(null);
    setHistory([]);
    setHistoryDetail(null);
    setHistoryCoverage(null);
    setHistoryError(null);
  }

  return {
    open,
    phase,
    prep,
    combined,
    batchRun,
    runAll,
    stopRun,
    batches,
    batchIndex,
    batch: currentBatch,
    setBatchIndex,
    preparedAt,
    result,
    error,
    stale,
    models,
    modelsError,
    modelId,
    setModelId,
    setOpen,
    markStale: () => setStale(true),
    loadModels,
    prepare,
    toggle,
    start,
    retryBatch,
    openFile,
    reset,
    history,
    historyLoading,
    historyError,
    historyDetail,
    historyCoverage,
    loadHistory,
    openHistory,
    retryHistory,
    deleteHistory,
  };
}
