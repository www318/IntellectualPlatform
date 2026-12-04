/**
 * WebdriverIO + tauri-driver 配置：驱动真实 macOS WKWebView。
 *
 * 前置条件（详见 README.md）：
 * 1. `cargo tauri build --debug --config ../e2e/tauri.e2e.json`（只给 E2E 打开
 *    withGlobalTauri，生产构建不受影响）。
 * 2. `cargo install tauri-driver`（WebDriver 服务，macOS 用系统 safaridriver）。
 * 3. `node fixtures/server.mjs`（夹具服务，onPrepare 会自动拉起）。
 */
import { spawn, type ChildProcess } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const here = path.dirname(fileURLToPath(import.meta.url));
const appPath =
  process.env.E2E_APP ||
  path.resolve(here, "../src-tauri/target/debug/ipx-desktop");

let fixture: ChildProcess | undefined;
let driver: ChildProcess | undefined;

export const config: WebdriverIO.Config = {
  runner: "local",
  hostname: "127.0.0.1",
  port: 4444,
  specs: ["./specs/**/*.spec.ts"],
  maxInstances: 1,
  capabilities: [
    {
      "tauri:options": { application: appPath },
      // E2E 需要同时驱动应用 UI 与内部状态；单窗口即可。
      "goog:chromeOptions": {},
    } as unknown as WebdriverIO.Capabilities,
  ],
  framework: "mocha",
  reporters: ["spec"],
  mochaOpts: { ui: "bdd", timeout: 120_000 },
  logLevel: "warn",
  waitforTimeout: 20_000,
  connectionRetryTimeout: 120_000,
  connectionRetryCount: 2,
  onPrepare: async () => {
    // 调试桥只在 E2E 环境启用。
    process.env.IPX_E2E = "1";
    fixture = spawn("node", [path.resolve(here, "fixtures/server.mjs")], {
      stdio: "inherit",
    });
    driver = spawn("tauri-driver", [], { stdio: "inherit" });
    await new Promise((resolve) => setTimeout(resolve, 2_000));
  },
  onComplete: async () => {
    fixture?.kill();
    driver?.kill();
  },
};
