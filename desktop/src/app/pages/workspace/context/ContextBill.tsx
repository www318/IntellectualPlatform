/**
 * 上下文账单：显示服务端真正装配了什么、在哪一步被截断，以及估算范围。
 *
 * 账单的 `coverage` 表示统计范围。`bundle_only` 只覆盖自动装配的来源，
 * 不能当成整次模型请求的用量；真实用量只在提供商返回后显示。
 */
import type { ContextBill, ContextItemReceipt } from "@ipx/ui-contract";

import type { ChatUsage } from "../../../../types";

const SECTION_TITLES: Record<string, string> = {
  conventions: "企业规范",
  experience: "历史经验",
  preferences: "偏好与记忆",
  facts: "项目事实",
  skills: "技能",
  guidance: "外部指南",
  attachments: "用户附件",
  history: "对话历史",
  retrieval: "知识库检索",
  tool_result: "工具结果",
};

const COVERAGE_TEXT: Record<string, string> = {
  bundle_only: "仅覆盖自动装配的上下文，不含系统提示、工具定义与模型输出预留。",
  model_request: "覆盖本次模型请求的全部输入。",
  legacy: "旧版分区账单，统计范围未声明。",
};

const STATUS_TEXT: Record<ContextItemReceipt["status"], string> = {
  included: "已纳入",
  partial: "部分纳入",
  omitted: "已省略",
  blocked: "已阻止",
};

function sectionTitle(name: string): string {
  return SECTION_TITLES[name] ?? name;
}

export interface ContextBillViewProps {
  bill: ContextBill | null;
  receipts?: ContextItemReceipt[];
  usage?: ChatUsage;
  emptyHint?: string;
}

export function ContextBillView({ bill, receipts, usage, emptyHint }: ContextBillViewProps) {
  if (!bill && !receipts?.length) {
    return <p className="ctx-empty">{emptyHint ?? "本轮还没有形成上下文账单。"}</p>;
  }
  const sections = bill?.sections ?? [];
  return (
    <div className="ctx-bill">
      <div className="ctx-bill-summary">
        <div>
          <span className="ctx-bill-key">输入估算</span>
          <strong>{bill ? `${bill.tokens} tokens` : "—"}</strong>
        </div>
        <div>
          <span className="ctx-bill-key">分区预算折算</span>
          <strong>{bill ? `${bill.budgetTokens} tokens` : "—"}</strong>
        </div>
        <div>
          <span className="ctx-bill-key">提供商输入用量</span>
          <strong>
            {usage && typeof usage.promptTokens === "number"
              ? `${usage.promptTokens} tokens`
              : "返回后显示"}
          </strong>
        </div>
        <div>
          <span className="ctx-bill-key">模型</span>
          <strong>{bill?.model || usage?.model || "未声明"}</strong>
        </div>
      </div>
      <p className="ctx-note">
        {COVERAGE_TEXT[bill?.coverage ?? "legacy"]}
        {bill?.truncated ? " 本轮存在截断或省略，明细见下。" : ""}
      </p>

      {sections.length > 0 ? (
        <ul className="ctx-bill-sections">
          {sections.map((section) => (
            <li key={section.section}>
              <span className="ctx-bill-section-name">{sectionTitle(section.section)}</span>
              <span className="ctx-bill-section-meta">
                {section.items} 条 · {section.tokens}/{section.budgetTokens} tokens
                {section.dropped > 0 ? ` · 省略 ${section.dropped} 条` : ""}
                {section.truncated ? " · 已截断" : ""}
              </span>
              {section.reasons.length > 0 ? (
                <span className="ctx-bill-reasons" title={section.reasons.join("；")}>
                  {section.reasons[0]}
                </span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}

      {receipts?.length ? (
        <ul className="ctx-receipts">
          {receipts.map((receipt) => (
            <li key={receipt.id} className={`ctx-receipt is-${receipt.status}`}>
              <span className="ctx-receipt-label">{receipt.label}</span>
              <span className="ctx-receipt-status">{STATUS_TEXT[receipt.status]}</span>
              {receipt.reasonCode ? (
                <span className="ctx-receipt-reason">{receipt.reasonCode}</span>
              ) : null}
              {typeof receipt.estimatedTokens === "number" ? (
                <span className="ctx-receipt-tokens">≈{receipt.estimatedTokens} tokens</span>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
