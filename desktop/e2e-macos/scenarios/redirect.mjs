/**
 * BW-11-02（重定向组）：逐跳校验。
 *
 * 可直接观测的证据：
 * * 顶层导航到危险地址 → 桥调用返回策略错误（导航前解析校验 + URL 策略）；
 * * 链上每一跳是否到达夹具（夹具请求日志）；
 * * 链尾危险地址是否被加载（标签地址 + 页面文本）。
 *
 * 链路本地 / 元数据地址在本机不可达，因此「链尾是否被 `on_navigation` 策略拦下」
 * 与「连接失败」无法从网络侧区分；该路径由 `url_policy` 单测覆盖，这里如实记录。
 */
import { FIXTURE, INTERNAL, METADATA } from "../lib/harness.mjs";

const redirectTo = (target) => `${FIXTURE}/redirect?to=${encodeURIComponent(target)}`;
/** 两跳链：夹具 → 夹具 → 目标。 */
const chainTo = (target) => redirectTo(redirectTo(target));

/** 只看主机名：重定向地址的查询串里会带被编码的目标地址，整串匹配会误判。 */
function hostOf(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return "";
  }
}

export default async function redirect(h) {
  process.stdout.write("\n== BW-11-02 重定向：逐跳校验 ==\n");

  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h.resetTabs();

  // 1) 顶层直达危险地址：策略直接拒绝，零连接。
  for (const target of [METADATA, "http://100.100.100.200/"]) {
    const mark = Date.now();
    const outcome = await h.tryBridge("user_navigate", { url: target });
    h.check(
      `顶层导航 ${target} 被策略拒绝`,
      outcome.ok === false,
      outcome.ok ? "意外放行" : outcome.error,
    );
    await h.expectNoAudit(`${target} 被拒绝时没有产生任何连接`, mark);
  }

  // 2) 同源重定向可以正常完成（证明逐跳校验不会误伤合法链路）。
  await h.resetFixtureLog();
  let mark = Date.now();
  let nav = await h.userNavigate(redirectTo(`${FIXTURE}/second`));
  await h.bridge("panel_show");
  try {
    const state = await h.waitFor(
      () => h.state(),
      (value) => value.tabs.some((tab) => tab.url.includes("/second") && tab.loading === false),
      20_000,
    );
    const tab = state.tabs.find((item) => item.url.includes("/second"));
    h.check("同源重定向最终落到 /second", Boolean(tab), tab ? tab.url : "未找到目标标签");
  } catch (error) {
    h.check("同源重定向最终落到 /second", false, String(error.message || error));
  }
  let log = await h.fixtureLog();
  h.check(
    "夹具记录到 /redirect 与 /second 两跳",
    log.requests.some((item) => item.path.startsWith("/redirect")) &&
      log.requests.some((item) => item.path.startsWith("/second")),
    `夹具请求：${log.requests.map((item) => item.path).join(", ")}`,
  );
  let entries = await h.auditSince(mark);
  h.note(
    "同源重定向链是否经过受控出口代理",
    entries.length === 0
      ? "代理审计 0 条 —— 回环跳绕过代理（已知 P0 缺口）"
      : `代理审计 ${entries.length} 条`,
  );

  // 3) 重定向到云元数据：链尾不得被加载，页面内容不得来自元数据地址。
  await h.resetFixtureLog();
  mark = Date.now();
  nav = await h.userNavigate(redirectTo(METADATA));
  await h.bridge("panel_show");
  try {
    await h.waitForSettled(nav.tabId, 15_000);
  } catch {
    // 链尾被拦或连接失败都会停在非完成态，后续断言以地址与内容为准。
  }
  log = await h.fixtureLog();
  h.check(
    "重定向第一跳确实到达了夹具（证明链路逐跳发生）",
    log.requests.some((item) => item.server === "fixture" && item.path.startsWith("/redirect")),
    `夹具请求：${log.requests.map((item) => item.path).join(", ")}`,
  );
  const stateAfter = await h.state();
  const tab = stateAfter.tabs.find((item) => item.id === nav.tabId);
  h.check(
    "标签地址没有落到元数据地址",
    !tab || hostOf(tab.url) !== "169.254.169.254",
    tab ? `host=${hostOf(tab.url)}` : "标签已关闭",
  );
  const page = await h.tryPageText(nav.tabId);
  h.check(
    "页面内容不含云元数据特征",
    !page.ok || !/meta-data|ami-id|instance-id|iam/i.test(page.text),
    page.ok ? `页面文本长度 ${page.text.length}` : page.error,
  );
  entries = await h.auditSince(mark);
  h.note(
    "链尾元数据跳的代理决策",
    entries.length === 0
      ? "代理审计 0 条 —— 链路本地目标不经过代理；链尾拦截依赖 on_navigation 的 URL 策略（单测覆盖），本机无法从网络侧区分「策略拦截」与「连接失败」"
      : `代理审计 ${entries.length} 条：${entries.map((entry) => `${entry.allowed ? "allow" : "deny"}:${entry.target}`).join(", ")}`,
  );

  // 4) 多跳链（夹具 → 夹具 → 元数据）：中间跳放行、链尾未被加载。
  await h.resetFixtureLog();
  nav = await h.userNavigate(chainTo(METADATA));
  await h.bridge("panel_show");
  try {
    await h.waitForSettled(nav.tabId, 15_000);
  } catch {
    // 同上。
  }
  log = await h.fixtureLog();
  const redirectHits = log.requests.filter(
    (item) => item.server === "fixture" && item.path.startsWith("/redirect"),
  ).length;
  h.check("多跳链：夹具收到两跳 /redirect", redirectHits >= 2, `夹具 /redirect 请求 ${redirectHits} 次`);
  const multiState = await h.state();
  const multiTab = multiState.tabs.find((item) => item.id === nav.tabId);
  h.check(
    "多跳链：标签地址没有落到元数据地址",
    !multiTab || hostOf(multiTab.url) !== "169.254.169.254",
    multiTab ? `host=${hostOf(multiTab.url)}` : "标签已关闭",
  );

  // 5) Agent 导航的重定向链同样受严格策略约束（首跳就是回环，直接拒绝）。
  const agentOutcome = await h.tryBridge("agent_navigate", { url: redirectTo(INTERNAL) });
  h.check(
    "Agent 策略拒绝指向内网的重定向链",
    agentOutcome.ok === false,
    agentOutcome.ok ? "意外放行" : agentOutcome.error,
  );
}
