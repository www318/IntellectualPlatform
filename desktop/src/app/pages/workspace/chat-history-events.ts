import { client } from "../../api";
import type { RunEventItem, RunEventPage } from "../../../types";

const HISTORY_EVENT_PAGE_LIMIT = 500;

/**
 * 读取一次运行的全部持久化事件。历史对话重新打开时只靠首屏 500 条会丢掉后续
 * 的过程、最终用量和上下文回执，因此沿服务端 next_after 翻到末页。
 */
export async function loadCompleteRunEvents(runId: string): Promise<RunEventItem[]> {
  const events: RunEventItem[] = [];
  let after = 0;
  for (;;) {
    const page = await client.request<RunEventPage>(
      `/runs/${encodeURIComponent(runId)}/events?format=json&after=${after}&limit=${HISTORY_EVENT_PAGE_LIMIT}`,
    );
    const batch = page.events ?? [];
    events.push(...batch);
    if (!batch.length) break;
    const next =
      page.next_after === undefined
        ? batch[batch.length - 1]?.aggregate_version
        : page.next_after;
    if (next == null || !Number.isFinite(next) || next <= after) break;
    after = next;
  }
  return events;
}
