/**
 * 上下文面板：区分「本轮准备」「实际使用」与「工作区状态」三种信息。
 *
 * 工作区信息只是 UI 已知状态；本轮准备是尚未发送的草稿；实际使用来自服务端
 * 账单与逐项回执。三者不能混着展示，否则用户会以为「打开了文件 = 已发送正文」。
 */
import { useState } from "react";

import type {
  ChatContextDraft,
  ContextAttachment,
  ContextBill,
  ContextItemReceipt,
  ContextPreview as ContextPreviewResult,
  ContextSnapshotSummary,
} from "@ipx/ui-contract";

import type { ChatUsage } from "../../../../types";
import { AttachmentList } from "./AttachmentList";
import { ContextBillView } from "./ContextBill";
import { ContextPreview } from "./ContextPreview";

export interface ChangedFileSummary {
  path: string;
  status: string;
}

export interface ContextPanelProps {
  workspaceName?: string | null;
  workspaceRoot?: string | null;
  gitBranch?: string | null;
  activePath?: string | null;
  dirty?: boolean;
  changedFiles: ChangedFileSummary[];
  draft: ChatContextDraft;
  estimatedTokens: number;
  /** 自动补充的来源只做解释，不代表本轮真的被纳入。 */
  autoSources: { label: string; value: string }[];
  canAddCurrentFile: boolean;
  canAddGitDiff: boolean;
  /** 编辑器/终端可能没有实例：能力缺失时按钮禁用并说明。 */
  canAddSelection: boolean;
  canAddTerminal: boolean;
  onAddCurrentFile: () => void;
  onAddFiles: () => void;
  onAddGitDiff: () => void;
  onAddSelection: () => void;
  onAddTerminal: () => void;
  onRemoveAttachment: (id: string) => void;
  onRefreshAttachment: (attachment: ContextAttachment) => void;
  onOpenChangedFile?: (path: string) => void;
  onShowGit?: () => void;
  bill: ContextBill | null;
  receipts: ContextItemReceipt[];
  usage?: ChatUsage;
  /** 调用级快照摘要：每次真实模型调用一条，正文不在这里。 */
  snapshots: ContextSnapshotSummary[];
  /** 发送前预览结果；null 表示尚未预览或已失效。 */
  preview: ContextPreviewResult | null;
  previewing: boolean;
  onPreview: () => void;
  busy: boolean;
}

type View = "draft" | "used";

const PHASE_LABEL: Record<string, string> = {
  answer: "回答",
  answer_after_tools: "工具结果后回答",
  plan: "规划",
  replan: "重新规划",
};

function phaseLabel(phase: string): string {
  return PHASE_LABEL[phase] ?? phase;
}

const CHANGE_LABEL: Record<string, string> = {
  untracked: "未跟踪",
  added: "新增",
  deleted: "删除",
  renamed: "重命名",
  conflicted: "冲突",
};

function changeLabel(status: string): string {
  return CHANGE_LABEL[status] ?? "修改";
}

export function ContextPanel(props: ContextPanelProps) {
  const [view, setView] = useState<View>("draft");
  // 附件正文预览（本地）与发送前预览（服务端估算）是两件事，状态分开命名。
  const [previewFile, setPreviewFile] = useState<ContextAttachment | null>(null);
  const changedPreview = props.changedFiles.slice(0, 8);

  return (
    <div className="insp-body ws-chat-context">
      <div className="ctx-tabs" role="tablist" aria-label="上下文视图">
        <button
          type="button"
          role="tab"
          aria-selected={view === "draft"}
          className={view === "draft" ? "on" : ""}
          onClick={() => setView("draft")}
        >
          本轮准备
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={view === "used"}
          className={view === "used" ? "on" : ""}
          onClick={() => setView("used")}
        >
          实际使用
        </button>
      </div>

      {view === "draft" ? (
        <>
          <div className="insp-section workspace-context-section">
            <h3>工作区</h3>
            <dl className="kv workspace-kv">
              <dt>项目</dt>
              <dd>{props.workspaceName || "—"}</dd>
              <dt>目录</dt>
              <dd>
                <code className="workspace-path" title={props.workspaceRoot ?? ""}>
                  {props.workspaceRoot || "未打开目录"}
                </code>
              </dd>
              <dt>分支</dt>
              <dd>{props.gitBranch || "非 Git 仓库"}</dd>
              <dt>当前文件</dt>
              <dd>
                <span className="workspace-path mono" title={props.activePath ?? "未打开文件"}>
                  {props.activePath || "未打开文件"}
                </span>
              </dd>
              <dt>保存</dt>
              <dd>
                {!props.activePath ? (
                  <span className="chip">未打开文件</span>
                ) : props.dirty ? (
                  <span className="chip warn">未保存</span>
                ) : (
                  <span className="chip ok">已保存</span>
                )}
              </dd>
              <dt>变更</dt>
              <dd>
                <span
                  className={`workspace-change-count${props.changedFiles.length > 0 ? " has-changes" : ""}`}
                >
                  {props.changedFiles.length}
                </span>{" "}
                个文件
              </dd>
            </dl>
          </div>

          <div className="insp-section">
            <h3>本轮附带</h3>
            <div className="ctx-add-row">
              <button
                type="button"
                disabled={props.busy || !props.canAddCurrentFile}
                title={
                  props.canAddCurrentFile
                    ? "附带当前编辑器内容（未保存版本）"
                    : "需要打开一个可编辑的文本文件"
                }
                onClick={props.onAddCurrentFile}
              >
                当前文件
              </button>
              <button type="button" disabled={props.busy} onClick={props.onAddFiles}>
                选择文件
              </button>
              <button
                type="button"
                disabled={props.busy || !props.canAddSelection}
                title={
                  props.canAddSelection
                    ? "附带编辑器里选中的行（未保存版本）"
                    : "需要打开一个文本文件并选中内容"
                }
                onClick={props.onAddSelection}
              >
                编辑器选区
              </button>
              <button
                type="button"
                disabled={props.busy || !props.canAddTerminal}
                title={
                  props.canAddTerminal
                    ? "附带终端里选中的可见输出"
                    : "需要先打开终端并选中输出"
                }
                onClick={props.onAddTerminal}
              >
                终端选区
              </button>
              <button
                type="button"
                disabled={props.busy || !props.canAddGitDiff}
                title={props.canAddGitDiff ? "附带未暂存变更的 Diff" : "当前没有可读取的变更"}
                onClick={props.onAddGitDiff}
              >
                Git Diff
              </button>
            </div>
            <AttachmentList
              attachments={props.draft.attachments}
              onRemove={props.onRemoveAttachment}
              onPreview={setPreviewFile}
              onRefresh={props.onRefreshAttachment}
            />
            <p className="ctx-note">
              预计材料用量：约 {props.estimatedTokens} tokens（本地估算，最终输入由服务端按实际模型与工具计算）
            </p>
            <div className="ctx-add-row">
              <button type="button" disabled={props.busy || props.previewing} onClick={props.onPreview}>
                {props.previewing ? "预览中…" : "发送前预览"}
              </button>
            </div>
            {props.preview ? (
              <div className="ctx-preview-summary">
                <div className="ctx-bill-summary">
                  <div>
                    <span className="ctx-bill-key">模型</span>
                    <strong>{props.preview.model}</strong>
                  </div>
                  <div>
                    <span className="ctx-bill-key">估算 / 预算</span>
                    <strong>
                      {props.preview.estimatedTokens} / {props.preview.budgetTokens} tokens
                    </strong>
                  </div>
                </div>
                <ul className="ctx-receipts">
                  {props.preview.attachments.map((item) => (
                    <li className={`ctx-receipt is-${item.status}`} key={item.id}>
                      <span className="ctx-receipt-label">{item.label || item.kind}</span>
                      <span className="ctx-receipt-status">
                        {item.status === "included"
                          ? "可发送"
                          : item.status === "partial"
                            ? "部分纳入"
                            : item.status === "blocked"
                              ? "被阻止"
                              : "省略"}
                      </span>
                      <span className="ctx-receipt-tokens">{item.estimatedTokens ?? 0} tokens</span>
                    </li>
                  ))}
                </ul>
                {props.preview.blockers.length > 0 ? (
                  <ul className="ctx-receipts">
                    {props.preview.blockers.map((blocker) => (
                      <li className="ctx-receipt is-blocked" key={`${blocker.code}-${blocker.message}`}>
                        <span className="ctx-receipt-status">{blocker.message}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                <p className="ctx-note">
                  {props.preview.estimateNote} 预览有效至 {new Date(props.preview.expiresAt).toLocaleTimeString()}
                  ，发送时会重新校验。
                </p>
              </div>
            ) : null}
          </div>

          <div className="insp-section">
            <h3>自动补充</h3>
            <dl className="kv workspace-kv">
              {props.autoSources.map((source) => (
                <div className="ctx-auto-row" key={source.label}>
                  <dt>{source.label}</dt>
                  <dd>{source.value}</dd>
                </div>
              ))}
            </dl>
            <p className="ctx-note">
              自动来源在服务端按权限解析，未选中前不代表已包含在本次请求里。
            </p>
          </div>

          {changedPreview.length > 0 ? (
            <div className="insp-section workspace-changes-section">
              <h3>
                变更文件<span className="count">{props.changedFiles.length}</span>
              </h3>
              <div className="workspace-changes-list">
                {changedPreview.map((file) => (
                  <button
                    className="workspace-change-row"
                    type="button"
                    key={file.path}
                    title={`打开 ${file.path} 的差异`}
                    onClick={() => props.onOpenChangedFile?.(file.path)}
                  >
                    <span className="workspace-change-name">{file.path}</span>
                    <span
                      className={`workspace-change-status${file.status === "conflicted" ? " is-conflict" : ""}`}
                    >
                      {changeLabel(file.status)}
                    </span>
                  </button>
                ))}
              </div>
              {props.changedFiles.length > changedPreview.length && props.onShowGit ? (
                <button className="workspace-more-changes" type="button" onClick={props.onShowGit}>
                  在源代码面板查看其余 {props.changedFiles.length - changedPreview.length} 项
                </button>
              ) : null}
            </div>
          ) : null}
        </>
      ) : (
        <div className="insp-section">
          <h3>实际使用</h3>
          {props.snapshots.length > 0 ? (
            <ul className="ctx-bill-sections">
              {props.snapshots.map((snapshot) => (
                <li key={snapshot.snapshotId}>
                  <span className="ctx-bill-section-name">
                    {phaseLabel(snapshot.phase)} · 第 {snapshot.attempt} 次
                  </span>
                  <span className="ctx-bill-section-meta">
                    {snapshot.estimatedInputTokens} / {snapshot.budgetTokens || "?"} tokens
                  </span>
                  <span className="ctx-bill-section-meta">
                    纳入 {snapshot.includedCount} · 省略 {snapshot.omittedCount}
                  </span>
                  {snapshot.truncated ? <span className="ctx-flag warn">已截断</span> : null}
                </li>
              ))}
            </ul>
          ) : null}
          <ContextBillView
            bill={props.bill}
            receipts={props.receipts}
            usage={props.usage}
            emptyHint="本轮还没有模型调用。发送问题后，这里显示服务端实际装配的材料与截断原因。"
          />
        </div>
      )}

      <ContextPreview attachment={previewFile} onClose={() => setPreviewFile(null)} />
    </div>
  );
}
