/**
 * E2E 公共工具：调试桥调用、夹具地址、轮询。
 *
 * 调试桥（`browser_e2e_bridge`）只在 IPX_E2E=1 时可用，用于让 E2E 驱动
 * Agent / 任务 / 安全场景——真实 GUI 自动化拿不到网关侧的 Agent 通道。
 */
export const FIXTURE = `http://127.0.0.1:${process.env.E2E_FIXTURE_PORT || 8787}`;
export const INTERNAL = `http://127.0.0.1:${process.env.E2E_INTERNAL_PORT || 8788}`;

type Bridge = Record<string, unknown>;

/** 调用桌面端调试桥；失败时抛出带原因的错误，便于断言。 */
export async function bridge(action: string, payload: Bridge = {}): Promise<Bridge> {
  const result = await browser.executeAsync(
    (act: string, args: Bridge, done: (value: unknown) => void) => {
      const tauri = (window as unknown as { __TAURI__?: { core: { invoke: Function } } })
        .__TAURI__;
      if (!tauri) {
        done({ __error: "window.__TAURI__ 未启用（需要用 e2e 配置构建）" });
        return;
      }
      (tauri.core.invoke as (cmd: string, a: unknown) => Promise<unknown>)(
        "browser_e2e_bridge",
        { action: act, payload: args },
      )
        .then((value) => done({ value }))
        .catch((error: unknown) => done({ __error: String(error) }));
    },
    action,
    payload,
  );
  const outcome = result as { value?: Bridge; __error?: string };
  if (outcome.__error) {
    throw new Error(outcome.__error);
  }
  return (outcome.value ?? {}) as Bridge;
}

/** 轮询直到条件成立，避免用固定 sleep。 */
export async function waitFor<T>(
  probe: () => Promise<T>,
  predicate: (value: T) => boolean,
  timeoutMs = 20_000,
  intervalMs = 250,
): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  let last: T = await probe();
  while (!predicate(last)) {
    if (Date.now() > deadline) {
      throw new Error(`等待超时：${JSON.stringify(last).slice(0, 400)}`);
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
    last = await probe();
  }
  return last;
}

/** 读取浏览器状态快照（标签 / 活动标签 / 出口端口 / 任务）。 */
export async function state(): Promise<{
  tabs: Array<{ id: string; url: string; title: string; loading: boolean; crashed: boolean; urlConfirmed: boolean }>;
  activeTabId: string | null;
  egressPort: number | null;
  allowLocalEgress: boolean;
  agentEnabled: boolean;
  tasks: Array<Record<string, unknown>>;
}> {
  return (await bridge("state")) as never;
}

/** 打开任务视图（UI 交互，验证真实界面而非仅后端）。 */
export async function openView(label: string): Promise<void> {
  const button = await $(`//button[normalize-space()="${label}"]`);
  await button.waitForDisplayed({ timeout: 10_000 });
  await button.click();
}

/** 读取页面快照文本（页面内容在子 WebView 里，WebDriver 只能通过桥读取）。 */
export async function pageText(): Promise<string> {
  const snapshot = (await bridge("read_page")) as { text?: string };
  return snapshot.text ?? "";
}
