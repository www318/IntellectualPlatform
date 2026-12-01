import type { PermissionMode } from "../types";
import { esc } from "../ui";

export type GuideStepKey = "directory" | "permission" | "message" | "tools" | "diff";

export interface FirstSessionInput {
  steps: Record<GuideStepKey, boolean>;
  workspace: { name: string; root: string; branch: string | null } | null;
  pathDraft: string;
  permissionMode: PermissionMode;
  latestRun: { id: string; status: string; question: string } | null;
  gitChanges: number;
  hasKb: boolean;
  goal: string;
}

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

function stepCard(index: number, done: boolean, body: string): string {
  const step = STEPS[index];
  return `<section class="fs-step${done ? " done" : ""}">
    <div class="fs-step-head">
      <span class="fs-step-no">${done ? checkIcon() : index + 1}</span>
      <div class="fs-step-title">
        <h2>${esc(step.title)}</h2>
        <p>${esc(step.desc)}</p>
      </div>
      ${done ? `<span class="chip ok">已完成</span>` : ""}
    </div>
    <div class="fs-step-body">${body}</div>
  </section>`;
}

function checkIcon(): string {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="m5 12.5 4.2 4L19 7"/></svg>`;
}

export function renderFirstSession(input: FirstSessionInput): string {
  const doneCount = STEP_ORDER.filter((key) => input.steps[key]).length;
  const percent = Math.round((doneCount / STEP_ORDER.length) * 100);
  const complete = doneCount === STEP_ORDER.length;
  const latest = input.latestRun;

  const directoryBody = input.workspace
    ? `<div class="fs-workspace">
        <div class="fs-workspace-main">
          <strong>${esc(input.workspace.name)}</strong>
          <span class="fs-path">${esc(input.workspace.root)}</span>
        </div>
        <div class="fs-workspace-side">
          ${input.workspace.branch ? `<span class="chip">Git · ${esc(input.workspace.branch)}</span>` : `<span class="chip">非 Git 目录</span>`}
          <button class="btn small" type="button" data-guide-action="choose-dir">更换目录</button>
        </div>
      </div>`
    : `<div class="fs-dir-row">
        <input id="guide-path" class="fs-input" value="${esc(input.pathDraft)}" placeholder="粘贴项目目录，例如 /Users/you/project" spellcheck="false" />
        <button class="btn" type="button" data-guide-action="open-path">打开</button>
        <button class="btn primary" type="button" data-guide-action="choose-dir">选择文件夹</button>
      </div>
      <p class="fs-hint">建议选一个有 Git 的项目：改坏了可以一键还原。</p>`;

  const permissionBody = `<div class="fs-modes">
      ${PERMISSIONS.map(
        (option) => `<button class="fs-mode${option.value === input.permissionMode ? " active" : ""}" type="button"
          data-guide-action="permission" data-guide-id="${option.value}">
          <span class="fs-mode-top"><strong>${esc(option.label)}</strong>${option.badge ? `<span class="chip brand">${esc(option.badge)}</span>` : ""}</span>
          <span class="fs-mode-desc">${esc(option.desc)}</span>
        </button>`,
      ).join("")}
    </div>
    <p class="fs-warning">「完全放开权限」不在桌面端提供：它会跳过全部检查，风险与自动执行不在一个量级。</p>`;

  const messageBody = `<div class="fs-goal">
      <label class="fs-label" for="guide-goal">第一条消息</label>
      <textarea id="guide-goal" class="fs-textarea" rows="4" spellcheck="false"
        placeholder="读一下这个项目，告诉我它是做什么的、怎么启动，不要改任何文件。">${esc(input.goal)}</textarea>
      <div class="fs-goal-actions">
        <button class="btn small" type="button" data-guide-action="example">填入示例</button>
        <span class="spacer"></span>
        <button class="btn primary" type="button" data-guide-action="prefill">填入对话并打开</button>
      </div>
      ${input.hasKb ? "" : `<p class="fs-warning">还没有知识库。AI 对话依赖知识库检索：请先在 Web 端创建知识库并上传文档，再回来发送。</p>`}
      <p class="fs-hint">点击后会打开「AI 对话」并填入这段目标；选择知识库后按 Enter 发送。发送成功后本步自动完成。</p>
      <p class="fs-hint">如果发送后提示模型或网关错误，先到 <button class="link-btn" type="button" data-nav="models">模型与路由</button> 检查 Provider 配置。</p>
    </div>`;

  const toolsBody = latest
    ? `<div class="fs-run">
        <div class="fs-run-main">
          <strong>${esc(latest.question || "（无问题描述）")}</strong>
          <span class="fs-hint">运行 ${esc(latest.id.slice(0, 8))} · ${esc(latest.status)}</span>
        </div>
        <button class="btn" type="button" data-guide-action="open-run">查看运行详情</button>
      </div>
      ${cardsPreview()}`
    : `<div class="fs-empty-inline">
        <span>还没有运行记录。先完成上一步，发送第一条消息。</span>
        <button class="btn small" type="button" data-guide-action="prefill">去发送</button>
      </div>`;

  const diffBody = input.workspace
    ? `<div class="fs-git">
        <div class="fs-git-main">
          <strong>${input.gitChanges > 0 ? `${input.gitChanges} 个文件有改动` : "当前没有未提交改动"}</strong>
          <span class="fs-hint">${input.gitChanges > 0 ? "打开工作台逐个文件审阅，也可以对着某一行写评论。" : "运行结束后回到这里刷新，或直接在代码工作台查看 git diff。"}</span>
        </div>
        <button class="btn primary" type="button" data-guide-action="open-git">打开 Git 审阅</button>
      </div>
      <p class="fs-hint">界面里的 diff 只用于跟进；交付前请自己跑一遍 git status 和 git diff。</p>`
    : `<p class="fs-hint">先完成第 1 步，选择项目目录后即可打开 Git 审阅。</p>`;

  return `<div class="fs-page">
    <div class="page-head">
      <div>
        <h1>跑通第一条会话</h1>
        <p>从选目录到审阅 diff，五步走完一次完整的 Agent 协作。</p>
      </div>
      <div class="actions">
        <span class="chip">${doneCount}/${STEP_ORDER.length} 步</span>
        <button class="btn" type="button" data-guide-action="skip">跳过引导</button>
      </div>
    </div>

    <div class="fs-layout">
      <div class="fs-main">
        <div class="fs-progress" aria-label="引导进度">
          <div class="fs-progress-track"><span style="width:${percent}%"></span></div>
          <span class="fs-progress-label">已完成 ${doneCount} / ${STEP_ORDER.length}</span>
        </div>
        ${stepCard(0, input.steps.directory, directoryBody)}
        ${stepCard(1, input.steps.permission, permissionBody)}
        ${stepCard(2, input.steps.message, messageBody)}
        ${stepCard(3, input.steps.tools, toolsBody)}
        ${stepCard(4, input.steps.diff, diffBody)}
      </div>

      <aside class="fs-rail">
        <section class="panel fs-rail-card">
          <div class="panel-head"><h2>${complete ? "五步已完成" : "本次引导"}</h2><span class="more">${percent}%</span></div>
          <div class="fs-rail-body">
            ${
              complete
                ? `<div class="fs-done-mark">${checkIcon()}</div>
                   <strong>第一条会话已经跑通</strong>
                   <p class="fs-hint">接下来可以继续在 AI 对话里提问，或进入代码工作台做更完整的项目协作。</p>
                   <div class="fs-rail-actions">
                     <button class="btn primary" type="button" data-guide-action="finish">返回工作台</button>
                     <button class="btn" type="button" data-guide-action="open-workspace">打开代码工作台</button>
                   </div>`
                : `<p class="fs-hint">完成清单里的步骤即可打勾。目录、权限与运行状态会保留在本地，下次打开继续。</p>
                   <ul class="fs-check-list">
                     ${STEP_ORDER.map(
                       (key, index) => `<li class="${input.steps[key] ? "done" : ""}">
                         <span class="fs-check">${input.steps[key] ? checkIcon() : index + 1}</span>
                         ${esc(STEPS[index].title)}
                       </li>`,
                     ).join("")}
                   </ul>`
            }
            <div class="fs-rail-foot">
              <span>想重新走一遍？</span>
              <button class="link-btn" type="button" data-guide-action="reset">重置引导</button>
            </div>
          </div>
        </section>
        <section class="panel fs-rail-card">
          <div class="panel-head"><h2>安全边界</h2></div>
          <div class="fs-rail-body">
            <p class="fs-hint">运行位置决定 Agent 能碰到哪些文件；权限模式决定它是否需要先问你。被拒绝的编辑不会落盘。</p>
            <button class="link-btn" type="button" data-nav="policies">查看策略与安全盘点</button>
          </div>
        </section>
      </aside>
    </div>
  </div>`;
}

function cardsPreview(): string {
  return `<div class="fs-cards">
    <div class="fs-card-preview">
      <span class="fs-card-tag">工具调用</span>
      <strong>查找到 3 个文件，执行了 1 条命令</strong>
      <small>折叠卡片，点开后可以看到实际读取与执行的内容。</small>
    </div>
    <div class="fs-card-preview">
      <span class="fs-card-tag">思考块</span>
      <strong>下一步准备先确认项目入口</strong>
      <small>Agent 对下一步的判断，用来判断它的计划是否合理。</small>
    </div>
    <div class="fs-card-preview">
      <span class="fs-card-tag">权限询问</span>
      <strong>允许编辑 index.html？</strong>
      <small>卡片内带变更预览，先把 diff 看完再决定允许或拒绝。</small>
    </div>
  </div>`;
}
