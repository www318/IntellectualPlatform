import type { ConversationMessage, ModelProfile, PermissionMode, ToolApproval } from "../../../types";
import { estimateTokens, type FrozenChatContext } from "@ipx/ui-contract";
import type { ChatTurn } from "./chat-stream";

/**
 * 对话面板的纯函数、常量与公开类型：时间/耗时文案、附件判断、历史消息还原、
 * 消息状态与内联审批预览。从 ChatPanel.tsx 原样拆出，不依赖 React。
 */

export const NO_KB = "";
/** 只把可读文本作为附件；二进制文件即使读出来也会变成乱码。 */
export const TEXT_FILE_RE = /\.(?:txt|md|markdown|mdx|json|jsonl|csv|tsv|log|ya?ml|toml|ini|conf|cfg|xml|html?|css|scss|sass|less|js|jsx|mjs|cjs|ts|tsx|py|rb|go|rs|java|kt|kts|swift|c|h|cc|cpp|hpp|cs|php|sh|bash|zsh|fish|sql|graphql|gql|vue|svelte|patch|diff|env)$/i;
export const TEXT_FILE_NAMES = /^(?:dockerfile|makefile|readme|license|\.env)/i;

export const MODEL_KEY = "ipx.desktop.chat.model";
export const MODEL_AUTO_KEY = "ipx.desktop.chat.model.auto";
export const MEMORY_EXTRACTION_KEY = "ipx.desktop.chat.memory";
export const CALL_LIMIT_KEY = "ipx.desktop.chat.callLimit";
export const DEFAULT_CALL_LIMIT = 16;
export const CALL_LIMIT_OPTIONS = [1, 4, 8, 16, 32] as const;
export const INSPECTOR_TAB_KEY = "ipx.desktop.workspace.inspector";
/** 打开历史会话时最多补齐多少个 Run 的执行过程与账单。 */
export const HISTORY_RUN_LIMIT = 8;

/**
 * 真正要作为显式模型发给服务端的 Profile id。
 *
 * `ipx.desktop.chat.model` 会跨会话（也跨租户）留在 localStorage 里；切换租户或
 * 删除/停用模型后，旧 id 在模型目录里已经找不到。此时 ModelPicker 会显示 Auto，
 * 但若仍把旧 id 当显式选择发送，服务端 resolve_run_model 会返回 404
 * 「Model profile not found」。所以只有自动路由关闭且选中的 Profile 仍存在并启用时
 * 才发送 id，否则交给服务端自动路由。
 */
export function explicitModelProfileId(
  auto: boolean,
  selectedId: string,
  models: readonly Pick<ModelProfile, "id" | "enabled">[],
): string | null {
  if (auto || !selectedId) return null;
  const selected = models.find((profile) => profile.id === selectedId);
  return selected?.enabled ? selectedId : null;
}

/**
 * Why an explicit model selection can no longer be sent.
 *
 * The picker must not quietly fall back to Auto when the user explicitly picked a
 * provider: that would spend money on a different model. Callers surface this
 * reason and require the user to pick another model or confirm Auto.
 */
export function modelSelectionIssue(
  auto: boolean,
  selectedId: string,
  models: readonly Pick<ModelProfile, "id" | "enabled">[],
): "missing" | "disabled" | null {
  if (auto) return null;
  if (!selectedId) return "missing";
  const selected = models.find((profile) => profile.id === selectedId);
  if (!selected) return "missing";
  return selected.enabled ? null : "disabled";
}

/** The call budget sent with each chat turn; memory is only an allowed purpose when enabled. */
export function callLimitsPayload(maxRequests: number, memoryExtraction: boolean) {
  return {
    max_requests: maxRequests,
    allowed_purposes: memoryExtraction
      ? ["answer", "planner", "memory", "tool"]
      : ["answer", "planner", "tool"],
    ttl_seconds: 3600,
    allow_fallback: false,
  };
}

/** Human label for the model trigger; never display "Auto" for a broken explicit choice. */
export function modelPickerLabel(
  auto: boolean,
  selectedId: string,
  models: readonly Pick<ModelProfile, "id" | "model" | "enabled">[],
): string {
  if (auto) return "Auto";
  if (!selectedId) return "选择模型";
  const selected = models.find((profile) => profile.id === selectedId);
  if (!selected) return "模型已失效";
  return selected.enabled ? selected.model : "模型已停用";
}

export const PERMISSION_OPTIONS: { value: PermissionMode; label: string; title: string }[] = [
  { value: "default", label: "默认审批", title: "默认审批：高风险工具先审批" },
  { value: "auto", label: "自动执行", title: "自动执行：仅关键操作审批" },
  { value: "read_only", label: "只读", title: "只读：仅低风险工具" },
];

export type ChatSide = "left" | "center" | "right";
export type ChatTab = "chat" | "context";

export interface ChangedFileSummary {
  path: string;
  status: string;
}

export interface ChatPanelProps {
  onClose: () => void;
  side: ChatSide;
  onSideChange: (side: ChatSide) => void;
  activePath: string | null;
  activeContent: string | null;
  activeBinary: boolean;
  onResizeStart: (edge: "left" | "right", startX: number) => void;
  workspaceName?: string | null;
  workspaceRoot?: string | null;
  gitBranch?: string | null;
  changedFiles?: ChangedFileSummary[];
  dirty?: boolean;
  onOpenChangedFile?: (path: string) => void;
  onShowGit?: () => void;
  /** 同步读取编辑器当前选区；没有选区返回 null。 */
  readEditorSelection?: () => { text: string; start: number; end: number } | null;
  /** 同步读取终端当前选区；没有选中返回空串。 */
  readTerminalSelection?: () => string;
}

export function readPref(key: string, fallback: string): string {
  try {
    return localStorage.getItem(key) ?? fallback;
  } catch {
    return fallback;
  }
}

export function writePref(key: string, value: string): void {
  try {
    if (value) localStorage.setItem(key, value);
    else localStorage.removeItem(key);
  } catch {
    // 存储不可用只影响下次启动的默认值。
  }
}

export function turnId(): string {
  return `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

/**
 * 把一条历史用户消息还原成冻结快照。
 *
 * 优先用结构化附件；只有旧消息才退回 `contexts`。绝不拿当前编辑器内容冒充历史正文。
 */
export function frozenFromTurn(turn: ChatTurn | undefined): FrozenChatContext {
  if (!turn) {
    return { revision: 0, attachments: [], receipts: [], omitted: [], estimatedTokens: 0 };
  }
  if (turn.contextAttachments?.length) {
    return {
      revision: 0,
      attachments: turn.contextAttachments,
      receipts: turn.contextAttachments.map((item) => ({
        id: item.id,
        kind: item.kind,
        label: item.label,
        status: item.truncated ? "partial" : "included",
        estimatedTokens: estimateTokens(item.content),
      })),
      omitted: turn.contextOmitted ?? [],
      estimatedTokens: turn.contextAttachments.reduce((sum, item) => sum + estimateTokens(item.content), 0),
    };
  }
  const attachments = (turn.contexts ?? []).map((context, index) => ({
    id: `replay_${index}`,
    kind: "file" as const,
    label: basename(context.path),
    relative_path: context.path,
    content: context.content,
    content_hash: "",
    origin: "disk" as const,
    truncated: context.truncated,
  }));
  return {
    revision: 0,
    attachments,
    receipts: attachments.map((item) => ({
      id: item.id,
      kind: "file" as const,
      label: item.label,
      status: item.truncated ? ("partial" as const) : ("included" as const),
      estimatedTokens: estimateTokens(item.content),
    })),
    omitted: [],
    estimatedTokens: attachments.reduce((sum, item) => sum + estimateTokens(item.content), 0),
  };
}

export function basename(path: string): string {
  return path.split("/").pop() || path;
}

export function isTextFile(name: string): boolean {
  return TEXT_FILE_RE.test(name) || TEXT_FILE_NAMES.test(name);
}

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export function chatClock(value?: number): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function chatDuration(value?: number): string {
  if (!value || value < 0) return "";
  if (value < 1000) return `${Math.round(value)}ms`;
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`;
  return `${Math.floor(value / 60_000)}m${String(Math.round((value % 60_000) / 1000)).padStart(2, "0")}s`;
}

/** 历史消息里保存的是拼接后的完整问题，展示与重放时去掉附件块。 */
export const CONTEXT_MARKER = "\n\n以下是用户从工作区引用的文件，请结合它们回答：";
export function stripContext(text: string): string {
  const index = text.indexOf(CONTEXT_MARKER);
  return (index >= 0 ? text.slice(0, index) : text).trim();
}

/** A conversation can contain runs whose failure never produced an assistant message. */
export interface ConversationRunState {
  id: string;
  status: string;
  answer?: string | null;
  error?: string | null;
  question?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

/**
 * Rebuild a conversation's display turns from persisted messages.  A failed
 * run has only the user's message row; re-open must still show its failure
 * instead of leaving an apparently unanswered question.
 */
export function restoreConversationTurns(
  messages: readonly ConversationMessage[],
  runs: readonly ConversationRunState[] = [],
): ChatTurn[] {
  const runById = new Map(runs.map((run) => [run.id, run]));
  const answeredRunIds = new Set(
    messages.filter((message) => message.role === "assistant" && message.run_id).map((message) => message.run_id as string),
  );
  const restored: ChatTurn[] = [];
  messages.forEach((message, index) => {
    const createdAt = message.created_at ? Date.parse(message.created_at) : undefined;
    const text = message.role === "user" ? stripContext(message.content) : message.content;
    if (message.role === "user") {
      restored.push({ id: `h${index}`, role: "user", text, prompt: text, createdAt });
    } else {
      restored.push({
        id: `h${index}`,
        role: "assistant",
        text,
        citations: message.citations ?? [],
        runId: message.run_id ?? undefined,
        createdAt,
      });
    }
    if (message.role !== "user" || !message.run_id) return;
    const run = runById.get(message.run_id);
    if (!run || answeredRunIds.has(run.id)) return;
    if (run.status === "failed") {
      restored.push({
        id: `h${index}-failed`,
        role: "assistant",
        text: run.answer ?? "",
        error: run.error || "运行失败",
        runId: run.id,
        createdAt: run.created_at ? Date.parse(run.created_at) : createdAt,
      });
    } else if (run.status === "cancelled") {
      restored.push({
        id: `h${index}-cancelled`,
        role: "assistant",
        text: "",
        cancelled: true,
        runId: run.id,
        createdAt: run.created_at ? Date.parse(run.created_at) : createdAt,
      });
    }
  });
  return restored;
}

export function historyTime(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const today = new Date();
  return date.toLocaleString("zh-CN",
    date.toDateString() === today.toDateString()
      ? { hour: "2-digit", minute: "2-digit", hour12: false }
      : { month: "2-digit", day: "2-digit" },
  );
}

/** 一轮回答的展示状态；消息徽标、锚点颜色与会话大纲共用。 */
export function turnViewState(turn: ChatTurn): { label: string; tone: string } {
  if (turn.error) return { label: "失败", tone: "danger" };
  if (turn.waitingApproval) return { label: "等待审批", tone: "warn" };
  if (turn.pendingAnswer) return { label: "待确认", tone: "warn" };
  if (turn.cancelled) return { label: "已停止", tone: "muted" };
  if (turn.answered) return { label: "已确认", tone: "done" };
  if (turn.syncing) return { label: "同步中", tone: "busy" };
  if (turn.streaming) return { label: "生成中", tone: "busy" };
  return { label: "已完成", tone: "done" };
}

export function inlineApprovalPreview(approval: ToolApproval): { title: string; body: string; note: string } {
  const args = approval.arguments ?? {};
  const command = [args.command, args.cmd, args.shell_command].find((value) => typeof value === "string");
  const path = typeof args.path === "string" ? args.path : "";
  const content = [args.content, args.patch, args.text].find((value) => typeof value === "string");
  const title = approval.tool_name === "local_run_command"
    ? "允许 Agent 执行此命令？"
    : "允许 Agent 执行此操作？";
  let body: string;
  if (typeof command === "string") {
    body = `$ ${command}`;
  } else if (typeof content === "string") {
    body = `${path ? `${path}\n` : ""}${content}`;
  } else {
    const safe = Object.fromEntries(Object.entries(args).map(([key, value]) =>
      /token|secret|password|credential|api[_-]?key/i.test(key) ? [key, "[已隐藏]"] : [key, value],
    ));
    body = JSON.stringify(safe, null, 2);
  }
  return {
    title,
    body: body.length > 4000 ? `${body.slice(0, 4000)}\n…（内容已截断）` : body,
    note: approval.tool_name === "local_run_command"
      ? "允许后只执行这一次命令，不会改变后续调用的审批策略。"
      : "允许后只执行这一次工具调用，不会改变后续调用的审批策略。",
  };
}
