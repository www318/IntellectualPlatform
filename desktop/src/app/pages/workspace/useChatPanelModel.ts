import { type ChatTurn } from "./chat-stream";
import { type ContextSnapshotSummary } from "@ipx/ui-contract";
import { NO_KB } from "./chat-panel-utils";

import type { ChatPanelProps } from "./chat-panel-utils";
import { useChatPanelCore } from "./useChatPanelCore";
import { useChatPanelStream } from "./useChatPanelStream";
import { useChatPanelActions } from "./useChatPanelActions";
import { useChatPanelHistory } from "./useChatPanelHistory";

/**
 * 对话面板模型：聚合并发四个逻辑 hook，并计算最近一次运行账单、消息大纲与选项列表。
 * 视图组件（ChatPanelHeader/Thread/Composer）只通过该模型读取状态与动作。
 */
export function useChatPanelModel(props: ChatPanelProps) {
  const core = useChatPanelCore(props);
  const stream = useChatPanelStream(core);
  const actions = useChatPanelActions(core, stream);
  const history = useChatPanelHistory(core);
  const { changedFiles, turns, agents, bases, activePath } = core;
  const { assistantLabels } = stream;

  const changed = changedFiles ?? [];
  // 「实际使用」只展示最近一次运行的账单与回执；草稿清单不能冒充已发送内容。
  const lastAssistant = [...turns].reverse().find((turn) => turn.role === "assistant");
  const lastRunBill = lastAssistant?.contextBill ?? null;
  const lastRunReceipts = lastAssistant?.contextReceipts ?? [];
  const lastSnapshots: ContextSnapshotSummary[] = lastAssistant?.contextSnapshots ?? [];
  const outlineItems = turns.reduce<{ user: ChatTurn; assistant?: ChatTurn }[]>(
    (items, turn, index) => {
      if (turn.role === "user") {
        const next = turns[index + 1];
        items.push({ user: turn, assistant: next?.role === "assistant" ? next : undefined });
      }
      return items;
    },
    [],
  );
  const lastAssistantIndex = turns.reduce(
    (last, turn, index) => (turn.role === "assistant" ? index : last),
    -1,
  );

  const agentOptions = [
    { value: "", label: "自动路由", title: "由 Agent 绑定自动选择" },
    ...agents.map((agent) => ({ value: agent.id, label: agent.name, title: agent.description })),
  ];
  const kbOptions = [
    { value: NO_KB, label: "不使用知识库", title: "不启用知识库检索" },
    ...bases.map((base) => ({ value: base.id, label: base.name, title: base.description ?? base.name })),
  ];
  const contextLabels = assistantLabels();
  const activeFileName = activePath ? activePath.split("/").filter(Boolean).pop() ?? activePath : null;

  return {
    ...core,
    ...stream,
    ...actions,
    ...history,
    changed,
    lastAssistant,
    lastRunBill,
    lastRunReceipts,
    lastSnapshots,
    outlineItems,
    lastAssistantIndex,
    agentOptions,
    kbOptions,
    contextLabels,
    activeFileName,
  };
}

export type ChatPanelModel = ReturnType<typeof useChatPanelModel>;
