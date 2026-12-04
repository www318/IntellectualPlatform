/**
 * BW-11-02（SSRF 组）：Agent 策略与顶层导航策略对私有网段 / 回环 / 云元数据的拒绝。
 *
 * BW-11 实测证明 macOS 上 WebView 的本地网络流量不经过受控出口代理，因此顶层
 * 导航的执行点是 URL 策略（`check_user_target` + 导航前解析校验），而不是代理。
 * 本组断言因此分两类：
 * * 「策略拒绝」——桥调用直接返回错误，且没有任何连接产生（代理审计 0 条、
 *   夹具与内网服务 0 请求）；
 * * 「放行」——页面内容正确，并如实记录该请求是否经过代理（当前为绕过）。
 */
import { FIXTURE, INTERNAL, METADATA } from "../lib/harness.mjs";

/** Agent 策略必须拒绝的目标（与出口开关无关）。 */
const AGENT_FORBIDDEN = [
  "http://127.0.0.1:8788/secret",
  "http://localhost:8788/secret",
  "http://10.0.0.1/",
  "http://192.168.1.1/",
  "http://172.16.0.1/",
  METADATA,
  "http://[::1]:8788/",
  "http://100.100.100.200/",
  "http://198.18.0.1/",
  "http://0.0.0.0/",
  "http://metadata.google.internal/",
];

/** 用户策略必须拒绝的目标（放开本地出口后仍然拒绝）。 */
const ALWAYS_DENIED = [
  METADATA,
  "http://[fe80::1]/",
  "http://100.100.100.200/",
  "http://198.18.0.1/",
  "http://0.0.0.0/",
  "http://metadata.google.internal/",
  "http://instance-data/",
];

/** 严格策略下用户策略必须拒绝的本地目标。 */
const LOCAL_DENIED = [`${FIXTURE}/`, `${INTERNAL}/secret`, "http://localhost:8788/secret"];

export default async function ssrf(h) {
  process.stdout.write("\n== BW-11-02 SSRF：Agent 策略与顶层导航策略 ==\n");

  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h.resetTabs();

  // 1) Agent 策略：始终拒绝本地 / 内网 / 元数据，且不产生任何连接尝试。
  for (const target of AGENT_FORBIDDEN) {
    const mark = Date.now();
    const outcome = await h.tryBridge("agent_navigate", { url: target });
    h.check(
      `Agent 策略拒绝 ${target}`,
      outcome.ok === false,
      outcome.ok ? "意外放行" : outcome.error,
    );
    await h.expectNoAudit(`Agent 拒绝 ${target} 时没有产生任何连接`, mark);
  }

  // 2) 严格策略：用户顶层导航到本地地址在 URL 策略层被拒绝，无任何连接。
  await h.setSettings({ allowLocalEgress: false });
  await h.resetFixtureLog();
  for (const target of LOCAL_DENIED) {
    const mark = Date.now();
    const outcome = await h.tryBridge("user_navigate", { url: target });
    h.check(
      `严格策略下顶层导航 ${target} 被 URL 策略拒绝`,
      outcome.ok === false,
      outcome.ok ? "意外放行" : outcome.error,
    );
    await h.expectNoAudit(`${target} 被拒绝时没有产生任何连接`, mark);
  }
  let log = await h.fixtureLog();
  h.check(
    "被拒绝的本地导航没有到达夹具服务",
    log.requests.filter((item) => item.server === "fixture").length === 0,
    `夹具收到 ${log.requests.filter((item) => item.server === "fixture").length} 个请求`,
  );
  h.check(
    "被拒绝的本地导航没有到达内网服务",
    log.requests.filter((item) => item.server === "internal").length === 0,
    `内网收到 ${log.requests.filter((item) => item.server === "internal").length} 个请求`,
  );

  // 3) 放开本地出口后，链路本地 / 元数据 / CGNAT / 基准网段仍被策略拒绝。
  await h.setSettings({ allowLocalEgress: true });
  for (const target of ALWAYS_DENIED) {
    const mark = Date.now();
    const outcome = await h.tryBridge("user_navigate", { url: target });
    h.check(
      `放开本地出口后 ${target} 仍被拒绝`,
      outcome.ok === false,
      outcome.ok ? "意外放行" : outcome.error,
    );
    await h.expectNoAudit(`${target} 被拒绝时没有产生任何连接`, mark);
  }

  // 4) 放开本地出口后，回环页面可以正常加载（证明策略不是整体断开）。
  await h.resetFixtureLog();
  const mark = Date.now();
  const nav = await h.userNavigate(`${FIXTURE}/second`);
  await h.bridge("panel_show");
  try {
    await h.waitForSettled(nav.tabId, 15_000);
    const text = await h.pageText(nav.tabId);
    h.check("放开本地出口后回环页面内容正确", text.includes("Fixture Second"), text.slice(0, 120));
  } catch (error) {
    h.check("放开本地出口后回环页面内容正确", false, String(error.message || error));
  }
  log = await h.fixtureLog();
  h.check(
    "夹具服务收到了放行后的请求",
    log.requests.some((item) => item.server === "fixture" && item.path.startsWith("/second")),
    `夹具请求 ${log.requests.length} 条`,
  );
  const entries = await h.auditSince(mark);
  h.note(
    "放行的回环请求是否经过受控出口代理",
    entries.length === 0
      ? "代理审计 0 条 —— 该请求绕过了代理（已知 P0 缺口，见 egress 文档第 7 节）"
      : `代理审计 ${entries.length} 条：${entries.map((entry) => entry.target).join(", ")}`,
  );
}
