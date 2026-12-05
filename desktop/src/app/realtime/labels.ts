/**
 * 实时连接的统一展示语义。
 *
 * `RealtimeConnection` 是数据层状态，页面不应各自翻译成不同的中文与色调。
 */
import type { RealtimeConnection } from "./realtime";

export interface ConnectionMeta {
  label: string;
  tone: "" | "ok" | "warn" | "danger" | "brand";
}

export const CONNECTION_META: Record<RealtimeConnection, ConnectionMeta> = {
  idle: { label: "未连接", tone: "" },
  connecting: { label: "连接中", tone: "brand" },
  live: { label: "实时", tone: "ok" },
  reconnecting: { label: "重连中", tone: "warn" },
  polling: { label: "轮询", tone: "warn" },
  closed: { label: "已结束", tone: "" },
  failed: { label: "连接失败", tone: "danger" },
};
