/**
 * Agent Run 事件的 SSE 打开器。
 *
 * RunDetail / AgentTimeline / Teams 共用同一个端点与续传参数，只是各自把
 * envelope 映射成不同的展示项；打开方式集中在这里，避免三份拷贝漂移。
 */
import { client } from "../api";

export interface RunEventEnvelope {
  event_id?: string;
  event_type?: string;
  tenant_id?: string;
  source?: string;
  aggregate_id?: string;
  aggregate_version?: number;
  occurred_at?: string;
  payload?: Record<string, unknown>;
}

/** 从 `after` 续传运行事件；非法 JSON 帧直接丢弃，不打断连接。 */
export async function* openRunEventStream(
  runId: string,
  after: number,
  signal: AbortSignal,
): AsyncGenerator<RunEventEnvelope, void, void> {
  for await (const frame of client.stream(
    `/runs/${encodeURIComponent(runId)}/events?after=${after}`,
    { signal },
  )) {
    try {
      yield JSON.parse(frame.data) as RunEventEnvelope;
    } catch {
      continue;
    }
  }
}
