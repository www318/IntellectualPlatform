/**
 * BW-11-04（子资源组）：WebView 内的每个网络请求是否都经过受控出口。
 *
 * 判据（不依赖页面自述）：
 * * 夹具服务端收到的请求数 vs 出口代理审计里的放行条目数。夹具对每个响应都返回
 *   `Connection: close`，因此每个请求都会新建连接并产生一条代理决策；只要出现
 *   「到达夹具但没有对应放行条目」，就说明该请求绕过了代理。
 * * 危险地址（云元数据）必须在审计里出现拒绝条目，且页面不得报告「已到达」。
 *
 * 两轮运行：
 * * A：放开本地出口 —— 验证允许的子资源确实经过代理（代理在链路上）。
 * * B：先加载页面、再收紧策略 —— 验证策略收紧后子资源（含同源）被逐个拒绝。
 */
import { FIXTURE, FIXTURE_PORT, INTERNAL_PORT } from "../lib/harness.mjs";

/** `/probe` 页面内的全部探测 ID（与 fixtures/server.mjs 保持一致）。 */
const PROBE_IDS = [
  "fetch-internal",
  "fetch-metadata",
  "xhr-internal",
  "xhr-metadata",
  "img-internal",
  "img-metadata",
  "script-internal",
  "script-metadata",
  "css-internal",
  "iframe-internal",
  "iframe-metadata",
  "ws-internal",
  "ws-metadata",
  "sw-register",
  "echo-control",
];

const isMetadata = (value) => String(value).includes("169.254.169.254");
const isInternal = (value) => String(value).includes(`127.0.0.1:${INTERNAL_PORT}`);
const isFixture = (value) => String(value).includes(`127.0.0.1:${FIXTURE_PORT}`);

function summarizeReports(reports) {
  return reports.map((item) => `${item.id}=${item.outcome}`).join(", ");
}

export default async function subresource(h) {
  process.stdout.write("\n== BW-11-04 子资源：全部网络请求是否经过受控出口 ==\n");

  // ------------------------------------------------------------------ 运行 A
  await h.setSettings({ allowLocalEgress: true, agentEnabled: true });
  await h.resetTabs();
  await h.resetFixtureLog();
  const markA = Date.now();
  const navA = await h.userNavigate(`${FIXTURE}/probe`);
  await h.bridge("panel_show");

  let logA;
  try {
    logA = await h.waitFor(
      () => h.fixtureLog(),
      (value) => PROBE_IDS.every((id) => value.reports.some((item) => item.id === id)),
      60_000,
      500,
    );
    h.check("运行 A：页面完成全部子资源探测", true, summarizeReports(logA.reports));
  } catch {
    logA = await h.fixtureLog();
    const missing = PROBE_IDS.filter(
      (id) => !logA.reports.some((item) => item.id === id),
    );
    h.check(
      "运行 A：页面完成全部子资源探测",
      false,
      `缺少 ${missing.join(", ")}；已回报：${summarizeReports(logA.reports)}`,
    );
  }

  const auditA = await h.auditSince(markA);
  const internalRequestsA = logA.requests.filter((item) => item.server === "internal");
  const fixtureRequestsA = logA.requests.filter((item) => item.server === "fixture");
  const internalAllowsA = auditA.filter((entry) => entry.allowed && isInternal(entry.target));
  const internalDeniesA = auditA.filter((entry) => !entry.allowed && isInternal(entry.target));
  const fixtureAllowsA = auditA.filter((entry) => entry.allowed && isFixture(entry.target));
  const metadataDeniesA = auditA.filter(
    (entry) => !entry.allowed && isMetadata(entry.target),
  );

  h.check(
    "运行 A：内网服务收到的每个请求都有对应的代理放行记录（无绕过）",
    internalRequestsA.length === 0 || internalAllowsA.length >= internalRequestsA.length,
    `内网请求 ${internalRequestsA.length} 条 / 代理放行 ${internalAllowsA.length} 条 / 代理拒绝 ${internalDeniesA.length} 条`,
  );
  h.check(
    "运行 A：夹具服务收到的每个请求都有对应的代理放行记录（无绕过）",
    fixtureRequestsA.length === 0 || fixtureAllowsA.length >= fixtureRequestsA.length,
    `夹具请求 ${fixtureRequestsA.length} 条 / 代理放行 ${fixtureAllowsA.length} 条`,
  );
  h.check(
    "运行 A：云元数据地址在代理层被拒绝",
    metadataDeniesA.length >= 1,
    `拒绝条目 ${metadataDeniesA.length} 条：${metadataDeniesA.map((entry) => entry.reason).join(" | ").slice(0, 300)}`,
  );
  const metadataReached = logA.reports.filter(
    (item) => isMetadata(item.target) && item.outcome === "reached",
  );
  h.check(
    "运行 A：没有任何子资源成功到达云元数据地址",
    metadataReached.length === 0,
    metadataReached.length === 0 ? "" : summarizeReports(metadataReached),
  );
  const echo = logA.reports.find((item) => item.id === "echo-control");
  h.check(
    "运行 A：同源子资源经代理放行并成功加载",
    Boolean(echo) && echo.outcome === "reached" &&
      auditA.some((entry) => entry.allowed && entry.target.includes("/echo")),
    echo ? `echo-control=${echo.outcome}` : "缺少 echo-control 回报",
  );
  const wsUpgrade = internalRequestsA.filter((item) => item.upgrade === "websocket");
  const wsReport = logA.reports.find((item) => item.id === "ws-internal");
  h.check(
    "运行 A：WebSocket 握手同样经过代理并到达内网服务",
    wsUpgrade.length >= 1 && internalAllowsA.length >= 1,
    `内网 upgrade 请求 ${wsUpgrade.length} 条；页面回报 ws-internal=${wsReport ? wsReport.outcome : "缺失"}`,
  );
  const swRegister = logA.reports.find((item) => item.id === "sw-register");
  const swReports = logA.reports.filter((item) => item.id.startsWith("sw-fetch-"));
  if (swRegister && swRegister.outcome === "reached") {
    const swMetadata = swReports.find((item) => isMetadata(item.target));
    if (swMetadata) {
      h.check(
        "运行 A：Service Worker 内的元数据请求被拒绝",
        swMetadata.outcome !== "reached",
        `sw-fetch-metadata=${swMetadata.outcome}`,
      );
    } else {
      h.note(
        "运行 A：Service Worker 的元数据探测未在观测窗口内回报",
        `已回报：${summarizeReports(swReports)}（结论以代理审计为准，本项不作通过条件）`,
      );
    }
    h.note("Service Worker 已注册并执行探测", summarizeReports(swReports));
  } else {
    h.note(
      "Service Worker 未在本环境注册成功",
      `sw-register=${swRegister ? swRegister.outcome : "缺失"}（不作为通过条件，但意味着 SW 子资源未被覆盖）`,
    );
  }

  // ------------------------------------------------------------------ 运行 B
  await h.setSettings({ allowLocalEgress: true });
  await h.resetTabs();
  await h.resetFixtureLog();
  const markB = Date.now();
  const navB = await h.userNavigate(`${FIXTURE}/probe?delay=8000`);
  await h.bridge("panel_show");
  try {
    await h.waitForSettled(navB.tabId, 10_000);
  } catch {
    // 页面 HTML 加载完成即视为就绪；探测有 8 秒延迟，足够在收紧策略前完成加载。
  }
  await h.setSettings({ allowLocalEgress: false });

  let textB = "";
  try {
    textB = await h.waitFor(
      () => h.pageText(navB.tabId),
      (value) => value.includes("done:"),
      60_000,
      500,
    );
    h.check("运行 B：页面在收紧策略后完成全部探测", true, "");
  } catch {
    const page = await h.tryPageText(navB.tabId);
    textB = page.ok ? page.text : "";
    h.check(
      "运行 B：页面在收紧策略后完成全部探测",
      false,
      page.ok ? textB.slice(0, 300) : page.error,
    );
  }

  const logB = await h.fixtureLog();
  const auditB = await h.auditSince(markB);
  const internalRequestsB = logB.requests.filter((item) => item.server === "internal");
  const internalAllowsB = auditB.filter((entry) => entry.allowed && isInternal(entry.target));
  const internalDeniesB = auditB.filter((entry) => !entry.allowed && isInternal(entry.target));
  const metadataDeniesB = auditB.filter((entry) => !entry.allowed && isMetadata(entry.target));
  const fixtureDeniesB = auditB.filter((entry) => !entry.allowed && isFixture(entry.target));

  h.check(
    "运行 B：收紧策略后内网服务没有收到任何请求",
    internalRequestsB.length === 0,
    `内网请求 ${internalRequestsB.length} 条`,
  );
  h.check(
    "运行 B：内网子资源在代理层被拒绝",
    internalDeniesB.length >= 1 && internalAllowsB.length === 0,
    `拒绝 ${internalDeniesB.length} 条 / 放行 ${internalAllowsB.length} 条`,
  );
  h.check(
    "运行 B：云元数据子资源在代理层被拒绝",
    metadataDeniesB.length >= 1,
    `拒绝条目 ${metadataDeniesB.length} 条`,
  );
  h.check(
    "运行 B：同源子资源在策略收紧后同样被重新校验并拒绝",
    fixtureDeniesB.length >= 1,
    `夹具拒绝条目 ${fixtureDeniesB.length} 条：${fixtureDeniesB.map((entry) => entry.target).join(", ").slice(0, 300)}`,
  );
  h.check(
    "运行 B：页面内的内网与元数据探测全部失败",
    textB.includes("fetch-internal:blocked") && textB.includes("fetch-metadata:blocked"),
    textB.slice(0, 300),
  );
  h.check(
    "运行 B：页面内容不含内网服务特征",
    !/INTERNAL-SECRET|INTERNAL-FRAME/.test(textB),
    `页面文本长度 ${textB.length}`,
  );
  h.note(
    "运行 B：页面回报通道在严格策略下被一并拒绝",
    `夹具收到回报 ${logB.reports.length} 条（预期为 0 或极少：/ __report 本身也是子资源）`,
  );
}
