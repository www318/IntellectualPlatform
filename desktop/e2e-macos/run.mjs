/**
 * 真实 macOS E2E 入口。
 *
 * 用法：
 *   node run.mjs                 # 全部场景
 *   node run.mjs ssrf redirect   # 指定场景
 *
 * 前置：`npm run build:app`（调试构建 + 独立 identifier，不污染真实用户数据）。
 */
import { Harness } from "./lib/harness.mjs";
import ssrf from "./scenarios/ssrf.mjs";
import redirect from "./scenarios/redirect.mjs";
import subresource from "./scenarios/subresource.mjs";
import provider from "./scenarios/provider.mjs";
import chrome from "./scenarios/chrome.mjs";
import providerChrome from "./scenarios/provider-chrome.mjs";
import counter from "./scenarios/counter.mjs";
import delivery from "./scenarios/delivery.mjs";
import agentCounter from "./scenarios/agent-counter.mjs";

const SCENARIOS = {
  ssrf,
  redirect,
  subresource,
  provider,
  chrome,
  "provider-chrome": providerChrome,
  counter,
  delivery,
  "agent-counter": agentCounter,
};

const requested = process.argv.slice(2).filter((arg) => !arg.startsWith("-"));
const selected = requested.length > 0 ? requested : Object.keys(SCENARIOS);
for (const name of selected) {
  if (!SCENARIOS[name]) {
    process.stderr.write(`未知场景：${name}（可选：${Object.keys(SCENARIOS).join(", ")}）\n`);
    process.exit(2);
  }
}

const harness = new Harness();
let fatal = "";
try {
  const state = await harness.start();
  process.stdout.write(
    `被测应用已就绪：出口代理端口 ${state.egressPort}，标签 ${state.tabs.length} 个\n`,
  );
  for (const name of selected) {
    try {
      await SCENARIOS[name](harness);
    } catch (error) {
      fatal = `${name} 场景异常中止：${error.message || error}`;
      process.stdout.write(`  [FAIL] ${fatal}\n`);
      harness.check(`${name} 场景执行完成`, false, String(error.stack || error).slice(0, 600));
    }
  }
} catch (error) {
  fatal = `启动失败：${error.message || error}`;
  process.stdout.write(`${fatal}\n`);
} finally {
  const reportPath = await harness.stop();
  const summary = harness.summary();
  process.stdout.write(
    `\n== 汇总：断言 ${summary.total} 条，通过 ${summary.passed}，失败 ${summary.failed}，观察项 ${summary.notes} ==\n`,
  );
  process.stdout.write(`报告：${reportPath}\n`);
  process.stdout.write(`应用日志：${reportPath.replace("report.json", "app.log")}\n`);
  if (fatal) process.stdout.write(`致命错误：${fatal}\n`);
  // 默认保留临时目录里的报告与应用日志便于排查；加 --clean 才清理。
  if (process.argv.includes("--clean")) harness.cleanup();
  process.exit(summary.failed > 0 || fatal ? 1 : 0);
}
