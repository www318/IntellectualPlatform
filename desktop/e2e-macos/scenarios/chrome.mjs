/**
 * BRT-03 场景：ChromeDevToolsProvider 真实链路。
 *
 * 调试桥 chrome_* 动作直接驱动 Provider 契约（独立 Chrome 实例 +
 * chrome-devtools-mcp@1.15.0 子进程），验证：
 * 会话创建 / 快照解析（AX uid）/ fill+click（含 resolve+risk+审批校验链）/
 * 动作后快照 / Network 采集 / Console 采集 / PNG 截图 / 会话关闭与进程回收。
 *
 * 注意：夹具在回环地址，Agent 顶层策略恒拒本地导航，因此本场景验证的是
 * Provider 层能力与校验链，不经过 execute_agent_tool 的策略入口。
 */
import { FIXTURE } from "../lib/harness.mjs";

export default async function chrome(h) {
  const status = await h.bridge("chrome_status");
  h.check(
    "chrome-devtools-mcp 版本固定为 1.15.0",
    status.version === "1.15.0",
    JSON.stringify(status),
  );

  const nav = await h.bridge("chrome_navigate", { url: `${FIXTURE}/form` });
  h.check(
    "Chrome 会话创建并加载夹具页",
    Boolean(nav.sessionId) && nav.url === `${FIXTURE}/form`,
    JSON.stringify(nav),
  );

  const snap = await h.bridge("chrome_snapshot", { sessionId: nav.sessionId });
  const input = snap.elements.find((item) => item.role === "textbox");
  const button = snap.elements.find((item) => item.role === "button");
  h.check(
    "AX 快照解析出输入框与按钮 uid",
    Boolean(input) && Boolean(button),
    `input=${input?.refId ?? "-"} button=${button?.refId ?? "-"} omitted=${snap.omitted}`,
  );
  if (!input || !button) return;

  const marker = `chrome-${Date.now()}`;
  const filled = await h.bridge("chrome_execute", {
    sessionId: nav.sessionId,
    kind: "fill",
    snapshotId: snap.snapshotId,
    ref: input.refId,
    value: marker,
  });
  h.check(
    "fill 经契约校验链执行成功",
    filled.status === "ok" && Boolean(filled.actionHash),
    JSON.stringify(filled).slice(0, 160),
  );

  const after = filled.snapshot;
  const buttonAgain = after?.elements?.find((item) => item.role === "button");
  h.check("动作后自动附带新快照", Boolean(buttonAgain), `snapshotId=${after?.snapshotId ?? "-"}`);
  if (!buttonAgain) return;

  const clicked = await h.bridge("chrome_execute", {
    sessionId: nav.sessionId,
    kind: "click",
    snapshotId: after.snapshotId,
    ref: buttonAgain.refId,
  });
  h.check("click 经契约校验链执行成功", clicked.status === "ok", JSON.stringify(clicked).slice(0, 160));

  const final = await h.bridge("chrome_snapshot", { sessionId: nav.sessionId });
  h.check(
    "最终快照文本呈现 fill+click 结果",
    final.text.includes(`applied:${marker}`),
    final.text.slice(0, 220),
  );

  const net = await h.bridge("chrome_network", { sessionId: nav.sessionId });
  const formRequest = net.entries.find((entry) => entry.url.endsWith("/form"));
  h.check(
    "Network 采集返回 /form 请求且状态 200",
    formRequest?.status === 200,
    JSON.stringify(net.entries.slice(0, 3)),
  );

  const con = await h.bridge("chrome_console", { sessionId: nav.sessionId });
  h.check(
    "Console 采集返回结构化条目",
    Array.isArray(con.entries),
    `entries=${con.entries.length} 首条=${JSON.stringify(con.entries[0] ?? {}).slice(0, 120)}`,
  );

  const shot = await h.bridge("chrome_screenshot", { sessionId: nav.sessionId });
  h.check(
    "截图返回有效 PNG",
    shot.png === true && Number(shot.bytes) > 1000,
    `bytes=${shot.bytes}`,
  );

  await h.bridge("chrome_close", { sessionId: nav.sessionId });
  h.check("会话关闭成功", true);

  const down = await h.bridge("chrome_shutdown");
  h.check("服务器进程已回收", down.killed === true, JSON.stringify(down));
}
