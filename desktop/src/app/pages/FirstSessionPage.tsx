import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";

import type { AgentRunSummary, KnowledgeBase, PermissionMode } from "../../types";
import { client } from "../api";
import { useNavigate } from "../router";
import { currentWorkspaceRoot } from "../workspace-root";

const FIRST_SESSION_KEY = "ipx.desktop.firstsession";
const EXAMPLE = "读一下这个项目，告诉我它是做什么的、怎么启动，不要改任何文件。";
const PERMISSION_KEY = "ipx.desktop.chat.permission";

interface Progress {
  permission: boolean;
  message: boolean;
  tools: boolean;
  diff: boolean;
  seen: boolean;
  dismissed: boolean;
  goal: string;
}

const FRESH: Progress = {
  permission: false,
  message: false,
  tools: false,
  diff: false,
  seen: false,
  dismissed: false,
  goal: "",
};

function loadProgress(): Progress {
  try {
    const raw = localStorage.getItem(FIRST_SESSION_KEY);
    if (!raw) return { ...FRESH };
    return { ...FRESH, ...(JSON.parse(raw) as Partial<Progress>) };
  } catch {
    return { ...FRESH };
  }
}

function saveProgress(progress: Progress): void {
  localStorage.setItem(FIRST_SESSION_KEY, JSON.stringify(progress));
}

function folderName(root: string): string {
  const parts = root.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] ?? root;
}

type GuideStepKey = "directory" | "permission" | "message" | "tools" | "diff";

const STEP_ORDER: GuideStepKey[] = ["directory", "permission", "message", "tools", "diff"];

const PERMISSIONS: { value: PermissionMode; label: string; desc: string; badge?: string }[] = [
  { value: "default", label: "询问权限", desc: "每次写文件和高风险命令都停下来确认，第一次使用建议保持这一档。", badge: "推荐" },
  { value: "auto", label: "自动执行", desc: "自动放行文件编辑，关键操作仍需审批；减少询问，但不保证绝对安全。" },
  { value: "read_only", label: "计划 / 只读", desc: "只允许低风险工具，不修改文件；适合先让 Agent 讲清楚打算怎么改。" },
];

const STEPS: { key: GuideStepKey; title: string; desc: string }[] = [
  {
    key: "directory",
    title: "选择一个项目目录",
    desc: "目录是 Agent 的活动边界：读文件、搜索、跑命令、看 Git 状态都只在这个目录里进行。",
  },
  {
    key: "permission",
    title: "从「询问权限」开始",
    desc: "先看清 Agent 想做什么，再逐步放权。会话运行中权限模式是锁住的，避免界面与生效权限不一致。",
  },
  {
    key: "message",
    title: "说出你想要什么",
    desc: "用大白话描述一个可验证的目标。不清楚项目时，先让它只读地讲清楚项目是做什么的。",
  },
  {
    key: "tools",
    title: "看它干活",
    desc: "运行详情里能看到工具调用、思考过程与权限询问。先看完 diff 再决定是否允许。",
  },
  {
    key: "diff",
    title: "逐个文件审阅",
    desc: "在代码工作台逐个文件查看 diff、写评论，并以磁盘上的 git diff 作为最终事实源。",
  },
];

function CheckIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4">
      <path d="m5 12.5 4.2 4L19 7" />
    </svg>
  );
}

function StepCard({ index, done, body }: { index: number; done: boolean; body: ReactNode }) {
  const step = STEPS[index];
  return (
    <section className={`fs-step${done ? " done" : ""}`}>
      <div className="fs-step-head">
        <span className="fs-step-no">{done ? <CheckIcon /> : index + 1}</span>
        <div className="fs-step-title">
          <h2>{step.title}</h2>
          <p>{step.desc}</p>
        </div>
        {done ? <span className="chip ok">已完成</span> : null}
      </div>
      <div className="fs-step-body">{body}</div>
    </section>
  );
}

function CardsPreview() {
  return (
    <div className="fs-cards">
      <div className="fs-card-preview">
        <span className="fs-card-tag">工具调用</span>
        <strong>查找到 3 个文件，执行了 1 条命令</strong>
        <small>折叠卡片，点开后可以看到实际读取与执行的内容。</small>
      </div>
      <div className="fs-card-preview">
        <span className="fs-card-tag">思考块</span>
        <strong>下一步准备先确认项目入口</strong>
        <small>Agent 对下一步的判断，用来判断它的计划是否合理。</small>
      </div>
      <div className="fs-card-preview">
        <span className="fs-card-tag">权限询问</span>
        <strong>允许编辑 index.html？</strong>
        <small>卡片内带变更预览，先把 diff 看完再决定允许或拒绝。</small>
      </div>
    </div>
  );
}

/**
 * 首次会话引导。
 *
 * 进度只存本地（`ipx.desktop.firstsession`），与经典界面共用同一个键。
 * 选择目录、打开 Git 面板等动作统一把用户送到工作区页完成。
 */
export function FirstSessionPage() {
  const navigate = useNavigate();
  const [progress, setProgress] = useState<Progress>(loadProgress);
  const [goalDraft, setGoalDraft] = useState(progress.goal);
  const [latestRun, setLatestRun] = useState<AgentRunSummary | null>(null);
  const [hasKb, setHasKb] = useState(false);
  const [permissionMode, setPermissionMode] = useState<PermissionMode>(
    () => (localStorage.getItem(PERMISSION_KEY) as PermissionMode) || "default",
  );
  const goalRef = useRef<HTMLTextAreaElement>(null);
  const root = currentWorkspaceRoot();

  useEffect(() => {
    let live = true;
    void client
      .request<AgentRunSummary[]>("/agent/runs?limit=1")
      .then((rows) => {
        if (live) setLatestRun(rows[0] ?? null);
      })
      .catch(() => undefined);
    void client
      .request<KnowledgeBase[]>("/knowledge-bases")
      .then((rows) => {
        if (live) setHasKb(rows.length > 0);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  const update = useCallback((patch: Partial<Progress>) => {
    setProgress((current) => {
      const next = { ...current, ...patch };
      saveProgress(next);
      return next;
    });
  }, []);

  const steps: Record<GuideStepKey, boolean> = {
    directory: Boolean(root),
    permission: progress.permission,
    message: progress.message,
    tools: progress.tools,
    diff: progress.diff,
  };
  const doneCount = STEP_ORDER.filter((key) => steps[key]).length;
  const percent = Math.round((doneCount / STEP_ORDER.length) * 100);
  const complete = doneCount === STEP_ORDER.length;
  const gitChanges = 0;

  function useExample() {
    setGoalDraft(EXAMPLE);
    goalRef.current?.focus();
  }

  function prefill() {
    const goal = goalDraft.trim() || EXAMPLE;
    update({ goal, seen: true });
    navigate("workspace");
  }

  function openRun() {
    if (!latestRun) return;
    update({ tools: true });
    navigate("task-detail", latestRun.id);
  }

  function skip() {
    update({ dismissed: true, seen: true });
    navigate("workspace");
  }

  function reset() {
    const next: Progress = { ...FRESH, seen: true };
    saveProgress(next);
    setProgress(next);
    setGoalDraft("");
  }

  function finish() {
    update({ seen: true });
    navigate("workspace");
  }

  function choosePermission(mode: PermissionMode) {
    localStorage.setItem(PERMISSION_KEY, mode);
    setPermissionMode(mode);
    update({ permission: true });
  }

  function gotoWorkspace() {
    navigate("workspace");
  }

  const directoryBody = root ? (
    <div className="fs-workspace">
      <div className="fs-workspace-main">
        <strong>{folderName(root)}</strong>
        <span className="fs-path">{root}</span>
      </div>
      <div className="fs-workspace-side">
        <span className="chip">非 Git 目录</span>
        <button className="btn small" type="button" onClick={gotoWorkspace}>
          更换目录
        </button>
      </div>
    </div>
  ) : (
    <>
      <div className="fs-dir-row">
        <input
          id="guide-path"
          className="fs-input"
          defaultValue={root ?? ""}
          placeholder="粘贴项目目录，例如 /Users/you/project"
          spellCheck={false}
        />
        <button className="btn" type="button" onClick={gotoWorkspace}>
          打开
        </button>
        <button className="btn primary" type="button" onClick={gotoWorkspace}>
          选择文件夹
        </button>
      </div>
      <p className="fs-hint">建议选一个有 Git 的项目：改坏了可以一键还原。</p>
    </>
  );

  const permissionBody = (
    <>
      <div className="fs-modes">
        {PERMISSIONS.map((option) => (
          <button
            key={option.value}
            className={`fs-mode${option.value === permissionMode ? " active" : ""}`}
            type="button"
            onClick={() => choosePermission(option.value)}
          >
            <span className="fs-mode-top">
              <strong>{option.label}</strong>
              {option.badge ? <span className="chip brand">{option.badge}</span> : null}
            </span>
            <span className="fs-mode-desc">{option.desc}</span>
          </button>
        ))}
      </div>
      <p className="fs-warning">「完全放开权限」不在桌面端提供：它会跳过全部检查，风险与自动执行不在一个量级。</p>
    </>
  );

  const messageBody = (
    <div className="fs-goal">
      <label className="fs-label" htmlFor="guide-goal">
        第一条消息
      </label>
      <textarea
        id="guide-goal"
        ref={goalRef}
        className="fs-textarea"
        rows={4}
        spellCheck={false}
        placeholder="读一下这个项目，告诉我它是做什么的、怎么启动，不要改任何文件。"
        value={goalDraft}
        onChange={(event) => setGoalDraft(event.target.value)}
      ></textarea>
      <div className="fs-goal-actions">
        <button className="btn small" type="button" onClick={useExample}>
          填入示例
        </button>
        <span className="spacer"></span>
        <button className="btn primary" type="button" onClick={prefill}>
          填入对话并打开
        </button>
      </div>
      {hasKb ? null : (
        <p className="fs-warning">
          还没有知识库。AI 对话依赖知识库检索：请先在 Web 端创建知识库并上传文档，再回来发送。
        </p>
      )}
      <p className="fs-hint">点击后会打开「AI 对话」并填入这段目标；选择知识库后按 Enter 发送。发送成功后本步自动完成。</p>
      <p className="fs-hint">
        如果发送后提示模型或网关错误，先到{" "}
        <button className="link-btn" type="button" onClick={() => navigate("models")}>
          模型与路由
        </button>{" "}
        检查 Provider 配置。
      </p>
    </div>
  );

  const toolsBody = latestRun ? (
    <>
      <div className="fs-run">
        <div className="fs-run-main">
          <strong>{latestRun.question || "（无问题描述）"}</strong>
          <span className="fs-hint">
            运行 {latestRun.id.slice(0, 8)} · {latestRun.status}
          </span>
        </div>
        <button className="btn" type="button" onClick={openRun}>
          查看运行详情
        </button>
      </div>
      <CardsPreview />
    </>
  ) : (
    <div className="fs-empty-inline">
      <span>还没有运行记录。先完成上一步，发送第一条消息。</span>
      <button className="btn small" type="button" onClick={prefill}>
        去发送
      </button>
    </div>
  );

  const diffBody = root ? (
    <>
      <div className="fs-git">
        <div className="fs-git-main">
          <strong>{gitChanges > 0 ? `${gitChanges} 个文件有改动` : "当前没有未提交改动"}</strong>
          <span className="fs-hint">
            {gitChanges > 0
              ? "打开工作台逐个文件审阅，也可以对着某一行写评论。"
              : "运行结束后回到这里刷新，或直接在代码工作台查看 git diff。"}
          </span>
        </div>
        <button className="btn primary" type="button" onClick={gotoWorkspace}>
          打开 Git 审阅
        </button>
      </div>
      <p className="fs-hint">界面里的 diff 只用于跟进；交付前请自己跑一遍 git status 和 git diff。</p>
    </>
  ) : (
    <p className="fs-hint">先完成第 1 步，选择项目目录后即可打开 Git 审阅。</p>
  );

  return (
    <section className="view active" data-panel="first-session">
      <div className="fs-page">
        <div className="page-head">
          <div>
            <h1>跑通第一条会话</h1>
            <p>从选目录到审阅 diff，五步走完一次完整的 Agent 协作。</p>
          </div>
          <div className="actions">
            <span className="chip">
              {doneCount}/{STEP_ORDER.length} 步
            </span>
            <button className="btn" type="button" onClick={skip}>
              跳过引导
            </button>
          </div>
        </div>

        <div className="fs-layout">
          <div className="fs-main">
            <div className="fs-progress" aria-label="引导进度">
              <div className="fs-progress-track">
                <span style={{ width: `${percent}%` }}></span>
              </div>
              <span className="fs-progress-label">
                已完成 {doneCount} / {STEP_ORDER.length}
              </span>
            </div>
            <StepCard index={0} done={steps.directory} body={directoryBody} />
            <StepCard index={1} done={steps.permission} body={permissionBody} />
            <StepCard index={2} done={steps.message} body={messageBody} />
            <StepCard index={3} done={steps.tools} body={toolsBody} />
            <StepCard index={4} done={steps.diff} body={diffBody} />
          </div>

          <aside className="fs-rail">
            <section className="panel fs-rail-card">
              <div className="panel-head">
                <h2>{complete ? "五步已完成" : "本次引导"}</h2>
                <span className="more">{percent}%</span>
              </div>
              <div className="fs-rail-body">
                {complete ? (
                  <>
                    <div className="fs-done-mark">
                      <CheckIcon />
                    </div>
                    <strong>第一条会话已经跑通</strong>
                    <p className="fs-hint">接下来可以继续在 AI 对话里提问，或进入代码工作台做更完整的项目协作。</p>
                    <div className="fs-rail-actions">
                      <button className="btn primary" type="button" onClick={finish}>
                        返回工作台
                      </button>
                      <button className="btn" type="button" onClick={gotoWorkspace}>
                        打开代码工作台
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    <p className="fs-hint">完成清单里的步骤即可打勾。目录、权限与运行状态会保留在本地，下次打开继续。</p>
                    <ul className="fs-check-list">
                      {STEP_ORDER.map((key, index) => (
                        <li key={key} className={steps[key] ? "done" : ""}>
                          <span className="fs-check">{steps[key] ? <CheckIcon /> : index + 1}</span>
                          {STEPS[index].title}
                        </li>
                      ))}
                    </ul>
                  </>
                )}
                <div className="fs-rail-foot">
                  <span>想重新走一遍？</span>
                  <button className="link-btn" type="button" onClick={reset}>
                    重置引导
                  </button>
                </div>
              </div>
            </section>
            <section className="panel fs-rail-card">
              <div className="panel-head">
                <h2>安全边界</h2>
              </div>
              <div className="fs-rail-body">
                <p className="fs-hint">
                  运行位置决定 Agent 能碰到哪些文件；权限模式决定它是否需要先问你。被拒绝的编辑不会落盘。
                </p>
                <button className="link-btn" type="button" onClick={() => navigate("policies")}>
                  查看策略与安全盘点
                </button>
              </div>
            </section>
          </aside>
        </div>
      </div>
    </section>
  );
}
