import { useEffect, useMemo, useRef, useState } from "react";

import { toast } from "../ui";
import { client } from "./api";
import {
  createDigest,
  createSession,
  startSession,
  type DigestFileInput,
} from "./change-reviews-api";
import { useNavigate } from "./router";
import { currentWorkspaceRoot } from "./workspace-root";
import { nativeWorkspace, workspaceApi, type ChangeDigest } from "../workspace";
import type { ModelProfile } from "../types";

/**
 * New Code Review（CR-13）：从本机真实 Git 变更发起一次多 Agent 审查。
 *
 * 流程与后端契约一一对应，不引入服务端没有的参数：
 * 1. 读取本机 Diff —— Rust `workspace_change_digest`（敏感文件过滤 + 内容脱敏 +
 *    单文件/总量截断），不读取静态样例数据；
 * 2. `POST /api/change-reviews/digests` 冻结本轮输入（服务端再做一次脱敏）；
 * 3. `POST /api/change-reviews/sessions`（deferExecution）登记会话与 Agent；
 * 4. `POST /api/change-reviews/sessions/{sid}/start` 启动执行，随后进入会话页看
 *    实时事件。
 *
 * 幂等：一次用户操作只生成一个 Idempotency-Key，重试复用同一个键；成功后才换新键。
 */

type Phase = "idle" | "reading" | "ready" | "creating" | "starting" | "started" | "failed";

interface Failure {
  stage: "read" | "digest" | "session" | "start";
  title: string;
  message: string;
}

const MAX_FILES_OPTIONS = [50, 100, 200];
const MAX_FILE_DIFF_CHARS_OPTIONS = [4000, 8000, 12000];

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function statusOf(error: unknown): number | undefined {
  return typeof error === "object" && error !== null && "status" in error
    ? Number((error as { status: unknown }).status)
    : undefined;
}

function classify(stage: Failure["stage"], error: unknown): Failure {
  const status = statusOf(error);
  const text = message(error);
  if (status === 0) {
    return { stage, title: "无法连接服务", message: text };
  }
  if (status === 402) {
    return { stage, title: "预算阻止了本次审查", message: text };
  }
  if (status === 404) {
    return { stage, title: "变更快照不存在或已被删除", message: text };
  }
  if (status === 503) {
    return { stage, title: "模型不可用", message: text };
  }
  return { stage, title: "操作失败", message: text };
}

export function ChangeReviewNewPage() {
  const navigate = useNavigate();
  const [phase, setPhase] = useState<Phase>("idle");
  const [digest, setDigest] = useState<ChangeDigest | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [models, setModels] = useState<ModelProfile[] | null>(null);
  const [modelsError, setModelsError] = useState("");
  const [modelProfileId, setModelProfileId] = useState("");
  const [maxFiles, setMaxFiles] = useState(200);
  const [maxFileDiffChars, setMaxFileDiffChars] = useState(8000);
  const [parallelAgents, setParallelAgents] = useState(4);
  const [includeSecurity, setIncludeSecurity] = useState(true);
  const [includeTest, setIncludeTest] = useState(true);
  const [includeArchitecture, setIncludeArchitecture] = useState(true);
  const [sessionId, setSessionId] = useState("");
  const idempotencyKey = useRef<string>(crypto.randomUUID());

  const workspaceRoot = currentWorkspaceRoot();
  const supported = nativeWorkspace && Boolean(workspaceRoot);

  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const profiles = await client.request<ModelProfile[]>("/model-profiles");
        if (!alive) return;
        const enabled = profiles.filter((item) => item.enabled);
        setModels(enabled);
        if (enabled.length > 0) setModelProfileId(enabled[0].id);
      } catch (cause) {
        if (!alive) return;
        setModels([]);
        setModelsError(message(cause));
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  const fileInputs = useMemo<DigestFileInput[]>(
    () =>
      (digest?.files ?? []).map((file) => ({
        path: file.path,
        status: file.status,
        additions: file.additions,
        deletions: file.deletions,
        diff: file.diff,
      })),
    [digest],
  );

  async function onRead() {
    setFailure(null);
    setPhase("reading");
    try {
      const next = await workspaceApi.changeDigest({
        maxFiles,
        maxFileDiffChars,
      });
      setDigest(next);
      setPhase("ready");
    } catch (cause) {
      setFailure(classify("read", cause));
      setPhase("failed");
    }
  }

  async function onCreate() {
    if (!digest || fileInputs.length === 0) return;
    setFailure(null);
    setPhase("creating");
    try {
      const created = await createDigest({
        branch: digest.branch,
        signature: digest.signature,
        stats: digest.stats as unknown as Record<string, number>,
        files: fileInputs,
        batches: [{ index: 1, files: fileInputs }],
      });
      const session = await createSession(
        {
          digestId: created.id,
          strategy: "full",
          deferExecution: true,
          options: {
            model_profile_id: modelProfileId,
            max_parallel_agents: parallelAgents,
            include_security: includeSecurity,
            include_test: includeTest,
            include_architecture: includeArchitecture,
          },
        },
        idempotencyKey.current,
      );
      setSessionId(session.review_id);
      // 本次用户操作已完成；下一次发起属于新的动作，换新的幂等键。
      idempotencyKey.current = crypto.randomUUID();
      setPhase("ready");
      toast(`已创建审查会话 ${session.review_id.slice(0, 8)}`, "ok");
    } catch (cause) {
      const stage: Failure["stage"] = sessionId ? "session" : "digest";
      setFailure(classify(stage, cause));
      setPhase("failed");
    }
  }

  async function onStart() {
    if (!sessionId) return;
    setFailure(null);
    setPhase("starting");
    try {
      await startSession(sessionId);
      setPhase("started");
      navigate("change-review-session", sessionId);
    } catch (cause) {
      setFailure(classify("start", cause));
      setPhase("failed");
    }
  }

  const stats = digest?.stats ?? null;
  const canCreate = phase === "ready" && fileInputs.length > 0 && !sessionId;
  const canStart = Boolean(sessionId) && phase !== "starting" && phase !== "started";

  return (
    <section className="view active" data-panel="change-review-new">
      <div className="page-head">
        <div>
          <h1>新建代码审查</h1>
          <p>读取本机 Git 变更 → 冻结 Digest → 创建会话 → 启动多 Agent 审查。</p>
        </div>
        <div>
          <button className="btn" type="button" onClick={() => navigate("change-reviews")}>
            返回列表
          </button>
        </div>
      </div>

      {!supported ? (
        <div className="ep-note">
          <strong>需要先打开工作区</strong>
          <p>
            变更内容由桌面端从本机 Git 工作区读取（敏感文件过滤 + 内容脱敏）。
            请先在「代码工作台」打开一个 Git 仓库目录，再回到本页发起审查。
          </p>
        </div>
      ) : (
        <div className="ep-note">
          <strong>工作区</strong>
          <p>{workspaceRoot}</p>
        </div>
      )}

      {failure ? (
        <div className="ep-error" role="alert">
          <strong>{failure.title}</strong>：{failure.message}
          <button
            className="btn"
            type="button"
            onClick={() => void (failure.stage === "read" ? onRead() : sessionId ? onStart() : onCreate())}
          >
            重试
          </button>
        </div>
      ) : null}

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>1 · 审查范围</h2>
        </div>
        <div className="ep-form">
          <div className="ep-grid-2">
            <label className="ep-field">
              <span>最多审查文件数</span>
              <select
                value={maxFiles}
                onChange={(event) => setMaxFiles(Number(event.target.value))}
              >
                {MAX_FILES_OPTIONS.map((value) => (
                  <option key={value} value={value}>
                    {value} 个文件
                  </option>
                ))}
              </select>
            </label>
            <label className="ep-field">
              <span>单文件 Diff 字符上限</span>
              <select
                value={maxFileDiffChars}
                onChange={(event) => setMaxFileDiffChars(Number(event.target.value))}
              >
                {MAX_FILE_DIFF_CHARS_OPTIONS.map((value) => (
                  <option key={value} value={value}>
                    {value} 字符
                  </option>
                ))}
              </select>
            </label>
          </div>
          <p className="ep-muted">
            范围是当前工作区的未提交变更（HEAD ↔ 工作区）。敏感文件（.env、密钥、凭据、
            secrets 目录）不会离开本机；疑似凭据行会被替换为 [REDACTED]。
          </p>
          <div className="ep-form-actions">
            <button
              className="btn"
              type="button"
              disabled={!supported || phase === "reading"}
              onClick={() => void onRead()}
            >
              {phase === "reading" ? "读取中…" : "读取本机变更"}
            </button>
          </div>
        </div>

        {stats ? (
          <ul className="ep-bullets">
            <li>
              分支 {digest?.branch || "未知"} · 变更 {stats.total} 个文件，进入范围{" "}
              {stats.included} 个（有 Diff {stats.withDiff} 个）
            </li>
            <li>
              +{stats.additions} / −{stats.deletions} · {stats.diffChars} 字符 Diff
            </li>
            <li>
              敏感 {stats.sensitive} · 二进制 {stats.binary} · 超大 {stats.tooLarge} ·
              无法读取/解码 {stats.unreadable + stats.undecodable} · 超出文件上限{" "}
              {stats.omittedByFileLimit}
            </li>
            {stats.redacted ? <li>内容脱敏 {stats.redacted} 行</li> : null}
            {stats.submodules ? <li>子模块 {stats.submodules} 个（只有路径）</li> : null}
            <li>部分截断 {stats.partial} 个文件</li>
          </ul>
        ) : null}

        {digest && digest.files.length > 0 ? (
          <details>
            <summary>查看本次发送的 {digest.files.length} 个文件</summary>
            <ul className="ep-bullets">
              {digest.files.map((file) => (
                <li key={file.path}>
                  {file.path} · {file.status} · +{file.additions} / −{file.deletions} ·{" "}
                  {file.diff ? `${file.diff.length} 字符` : "仅路径"}
                </li>
              ))}
            </ul>
          </details>
        ) : null}

        {digest && digest.files.length === 0 ? (
          <p className="ep-muted">没有可发送的变更：文件都被过滤，或没有可用的文本 Diff。</p>
        ) : null}
      </section>

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>2 · Reviewer 与审查策略</h2>
        </div>
        <div className="ep-form">
          <label className="ep-field">
            <span>模型 Profile</span>
            {modelsError ? (
              <span className="ep-error">无法读取模型配置：{modelsError}</span>
            ) : models === null ? (
              <span className="ep-muted">正在读取模型配置…</span>
            ) : models.length === 0 ? (
              <span className="ep-muted">
                没有启用的 Model Profile，请先在「模型」页启用后再发起审查。
              </span>
            ) : (
              <select
                value={modelProfileId}
                onChange={(event) => setModelProfileId(event.target.value)}
              >
                {models.map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name && profile.name !== profile.model
                      ? `${profile.name} · ${profile.model}`
                      : profile.model}
                  </option>
                ))}
              </select>
            )}
          </label>
          <div className="ep-grid-2">
            <label className="ep-field">
              <span>并行 Agent 数（1–4）</span>
              <input
                type="number"
                min={1}
                max={4}
                value={parallelAgents}
                onChange={(event) =>
                  setParallelAgents(Math.max(1, Math.min(4, Number(event.target.value) || 1)))
                }
              />
            </label>
            <label className="ep-field">
              <span>参与角色</span>
              <span>
                <label>
                  <input
                    type="checkbox"
                    checked={includeSecurity}
                    onChange={(event) => setIncludeSecurity(event.target.checked)}
                  />{" "}
                  安全
                </label>{" "}
                <label>
                  <input
                    type="checkbox"
                    checked={includeTest}
                    onChange={(event) => setIncludeTest(event.target.checked)}
                  />{" "}
                  测试
                </label>{" "}
                <label>
                  <input
                    type="checkbox"
                    checked={includeArchitecture}
                    onChange={(event) => setIncludeArchitecture(event.target.checked)}
                  />{" "}
                  架构
                </label>
              </span>
            </label>
          </div>
          <p className="ep-muted">
            角色由服务端按文件类型确定性规划；被跳过的角色会记录原因，不会声称「全量审查」。
            变更文件路径、增删行数与过滤后的 Diff 会发送到所选模型供应商。
          </p>
        </div>
      </section>

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>3 · 创建并启动</h2>
        </div>
        <div className="ep-form-actions">
          <button
            className="btn primary"
            type="button"
            disabled={!canCreate}
            onClick={() => void onCreate()}
          >
            {phase === "creating" ? "创建中…" : "创建 Digest 与会话"}
          </button>
          <button
            className="btn primary"
            type="button"
            disabled={!canStart}
            onClick={() => void onStart()}
          >
            {phase === "starting" ? "启动中…" : "启动审查"}
          </button>
          {sessionId ? (
            <button
              className="btn"
              type="button"
              onClick={() => navigate("change-review-session", sessionId)}
            >
              进入会话
            </button>
          ) : null}
        </div>
        <p className="ep-muted">
          {sessionId
            ? `会话 ${sessionId} 已创建（输入已冻结）。启动后可在会话页实时观察 Reviewer 执行。`
            : "创建会冻结本次审查输入：之后工作区再变化也不会影响这一轮审查结果。"}
        </p>
        <p className="ep-muted">
          重复点击不会创建第二个审查任务：同一次操作复用同一个幂等键，服务端返回同一个会话。
        </p>
      </section>

      {sessionId ? (
        <div className="ep-note">
          <strong>下一步</strong>
          <p>
            启动后进入会话页查看 Reviewer 执行、Finding 与 Decision；也可以在会话页继续创建
            Analysis Batch（Reviewer 决策批次）。
          </p>
        </div>
      ) : null}
    </section>
  );
}
