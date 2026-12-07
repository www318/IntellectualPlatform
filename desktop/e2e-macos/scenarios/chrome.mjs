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
  // BW-12 后 Chrome 流量同样经出口代理：夹具在回环地址，需先放宽顶层开关
  // （与 README「顶层导航必须先 allowLocalEgress=true」一致；场景保持自洽，
  // 不依赖其他场景的执行顺序）。
  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });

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

  // ---- BRT-08：证据采集（脱敏后的 Network/Console + PNG）----
  const evidenceNav = await h.bridge("chrome_navigate", { url: `${FIXTURE}/form` });
  const evidence = await h.bridge("chrome_evidence", { sessionId: evidenceNav.sessionId });
  const evidenceFormRequest = (evidence.network ?? []).find((entry) => entry.url.endsWith("/form"));
  h.check(
    "证据报告含脱敏 Network 条目",
    evidence.reportBytes > 100 && evidenceFormRequest?.status === 200 && !evidenceFormRequest.url.includes("?"),
    `report=${evidence.reportBytes}B network=${(evidence.network ?? []).length} 条`,
  );
  h.check(
    "证据含截图字节流（PNG）",
    Number(evidence.screenshotBytes ?? 0) > 1000,
    `screenshot=${evidence.screenshotBytes}B`,
  );
  h.check(
    "证据 page.url 去查询串、page 摘要完整",
    evidence.page?.url === `${FIXTURE}/form` && Number(evidence.page?.elementCount) >= 2,
    JSON.stringify(evidence.page ?? {}),
  );
  await h.bridge("chrome_close", { sessionId: evidenceNav.sessionId });

  await h.bridge("chrome_close", { sessionId: nav.sessionId });
  h.check("会话关闭成功", true);

  // ---- BW-12：出口强制——Chrome 后端关闭 WKWebView 无法关闭的本地绕过 ----
  await h.setSettings({ allowLocalEgress: true });
  const markA = Date.now();
  const probeNav = await h.bridge("chrome_navigate", { url: `${FIXTURE}/probe` });
  await h.waitFor(
    () => h.bridge("chrome_snapshot", { sessionId: probeNav.sessionId }),
    (snap) => snap.text.includes("done:15"),
    90_000,
    1000,
  );
  const auditA = await h.auditSince(markA);
  const internalAllows = auditA.filter(
    (entry) => entry.allowed && String(entry.target).includes(":8788"),
  );
  h.check(
    "Chrome 子资源强制经过出口代理（回环目标不再绕过）",
    internalAllows.length >= 5,
    `allow→8788 ${internalAllows.length} 条 / 审计总 ${auditA.length} 条`,
  );
  await h.bridge("chrome_close", { sessionId: probeNav.sessionId });

  // 严格策略：回环目标在代理层被拒（顶层即失败，子资源无从谈起）。
  await h.setSettings({ allowLocalEgress: false });
  const markB = Date.now();
  const strict = await h
    .bridge("chrome_navigate", { url: `${FIXTURE}/probe` })
    .catch((error) => ({ error: String(error.message || error) }));
  await new Promise((resolve) => setTimeout(resolve, 1500));
  const auditB = await h.auditSince(markB);
  const denies = auditB.filter((entry) => !entry.allowed);
  h.check(
    "严格策略下回环目标被代理层拒绝",
    denies.length >= 1,
    `deny ${denies.length} 条；导航结果=${strict.error ? "失败（预期）" : `session ${strict.sessionId}`}`,
  );
  if (strict.sessionId) await h.bridge("chrome_close", { sessionId: strict.sessionId }).catch(() => {});

  const down = await h.bridge("chrome_shutdown");
  h.check("服务器进程已回收", down.killed === true, JSON.stringify(down));
}
