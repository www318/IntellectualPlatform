# BRT-01 审计报告：现有 Browser Runtime 与 Chrome DevTools MCP 集成清单差距

- 审计日期：2026-12-07
- 审计范围：
  - `desktop/src-tauri/src/browser/`（21 个 Rust 模块，约 9400 行）
  - `deployments/postgres/migrations/V119__desktop_browser_task_tools.sql`（8 个 `browser_task_*` 工具契约）
  - `services/agent_runtime/browser_budget.py`、`services/agent_runtime/execution.py`
  - `desktop/src/app/pages/workspace/BrowserWorkspace.tsx`、`BrowserPages.tsx`
  - `docs/desktop/browser-acceptance-report.md`（BW-10/11 验收基线）
- 背景：外部《Chrome DevTools MCP 项目深度分析》提出 BRT-01~16 候选增强清单，本审计逐项核对 IPX 现有实现，避免重复开发。

## 状态说明

- ✅ 已实现：代码落地且有自动化测试/验收证据
- 🟡 部分：核心存在但有明确缺口，或实现方式与 BRT 建议不同
- ❌ 缺失：仓库中无对应实现痕迹

## 逐项判定

| BRT | 能力 | 状态 | 证据与说明 |
|-----|------|------|-----------|
| 01 | Browser Task Runtime 本体 | ✅ 已实现 | `task.rs` / `task_state.rs` / `task_step.rs` / `executor.rs` / `task_repository.rs`：11 态状态机（created/planning/ready/running/paused/waitingApproval/recovering/needsUserInput/completed/failed/cancelled）、执行循环 claim/release 幂等、恢复六项检查、不确定步骤禁止盲目重放；165 项 Rust 单测通过（见验收报告第 0 节） |
| 02 | 统一 Browser Provider 接口契约 | ❌ 缺失 | 无 `BrowserProvider` trait；`core.rs:609` 直接以 Tauri `WebviewBuilder` 创建 WKWebView，后端硬编码，无可切换抽象层 |
| 03 | Chrome DevTools MCP / CDP 适配 | ❌ 缺失 | 全仓库无 CDP / chrome-devtools-mcp / puppeteer 集成痕迹；`e2e_control.rs:7-9` 明确记载 macOS 上 tauri-driver 无法附加 Tauri 内部 WKWebView，仅以调试态回环控制通道替代（Release 产物不含该模块） |
| 04 | 浏览器 Session 生命周期管理 | 🟡 部分 | 已有：标签创建/关闭（`core.rs:490` `close_tab`）、导航 generation 校验、快照 TTL 10 分钟 / 元素引用 TTL 2 分钟（`snapshot.rs:13-16`）。缺口：无空闲标签回收、无浏览器进程重连、验收报告第 13/14 项（资源泄漏、长时间运行）标注**未验证** |
| 05 | AX Tree 与 Snapshot UID 映射 | 🟡 部分（不同方案） | `snapshot.rs:18-106`：JS 注入采集元素语义（role/name/tag/inputType/visible/enabled/editable/domPath）并过滤敏感字段（password/token/otp 等计入 omitted）。与 DevTools MCP 差异：**非 CDP Accessibility Tree**，role 为启发式映射；refId 每次快照重排（e1..eN），无 `loaderId_backendNodeId` 式跨快照 UID 复用（现有设计以「动作必须紧跟最新快照」的 TTL 策略替代） |
| 06 | 导航、点击、表单操作 | 🟡 部分 | 支持动作集：navigate / read_page / click / fill / wait / verify（V119 契约 + `actions.rs:157-220`，含可见性/禁用校验与 input/change 事件触发）。缺失：hover、drag、press_key、type_text、文件上传、原生 select 弹层处理 |
| 07 | Console 与 Network Collector | ❌ 缺失 | `events.rs` 仅处理导航生命周期事件（load/title，Current/Stale/Unknown 归属）；`egress.rs` 是受控出口代理（安全管控用途），不对 Agent 暴露请求记录。无 console 消息读取、无 network request 列表/详情工具。**关联安全缺口**：验收报告第 6 项——fetch/XHR/img/script/iframe/WebSocket 等子资源绕过代理直达内网，实测未通过 |
| 08 | Screenshot 与 Evidence Artifact | ❌ 缺失 | desktop 侧 `screenshot` 关键字 0 命中；`downloads.rs` 仅记录下载文件。任务结果通过 `root_run_id` 关联运行链路，但无页面截图/网络快照等证据产物接入 Artifact 体系 |
| 09 | Performance Trace 分析 | ❌ 缺失 | 0 痕迹。WKWebView 架构上不提供 CDP Tracing 能力，需独立 Chrome 实例路线 |
| 10 | Heap Snapshot 内存诊断 | ❌ 缺失 | 0 痕迹，同上 |
| 11 | 租户隔离、URL Policy 与审批 | ✅ 基本实现 | `url_policy.rs`：用户/Agent 双策略 + 导航前 DNS 解析校验；`risk.rs`：Medium/High/Critical 三级，支付/删除等不可逆操作无论审批一律拒绝；`actions.rs`：一次性审批令牌；V119：`browser_task_create` 逐次审批、工具按租户写入 `tool_definitions`（transport=device）。剩余缺口即第 07 项的子资源出口 |
| 12 | Browser QA Agent | ❌ 缺失 | 无 QA 类 Agent 定义，无消费 `browser_task_*` 结果的编排角色 |
| 13 | Coding Agent 自动修复闭环 | ❌ 缺失 | 浏览器执行结果 → Coding Agent / Change Review 的反馈机制不存在 |
| 14 | Browser Workspace UI | 🟡 部分 | `BrowserWorkspace.tsx`（785 行）+ `BrowserPages.tsx`（784 行）已有浏览器页面与任务展示；DevTools Inspector（Console/Network/Performance 分面板）不存在 |
| 15 | Playwright 回归测试集成 | 🟡 部分（仅开发侧） | `pyproject.toml:31` 含 `playwright>=1.49,<2` dev 依赖；`desktop/e2e/browser/product-acceptance.mjs` 与 `.screenshots/*.mjs` 为 UI 验收脚本。缺口：`desktop/e2e` 的 12 个 spec 未执行（仅 Linux/Windows 可跑，验收报告第 12 项），未接入产品 CI |
| 16 | 多 Agent 端到端验证 | 🟡 部分 | 已实现并验证：Pause/Resume/Cancel、预算网关权威推送（`budget_sync.rs` sequence 严格递增去重 + `browser_budget.py` 从 model_usage/cost_entries 派生用量）、导航时间线（环形 32 条）、任务与 root_run_id 关联。缺口：Supervisor 派发浏览器任务、QA→Fix→回归的多 Agent 编排回路不存在 |

## 现有工具清单（审计基线）

- 页面动作类（保留）：`browser_read_page` / `browser_navigate` / `browser_click` / `browser_fill`
- 任务类（V119，schema 1.0.0，transport=device）：
  - `browser_task_create`（MEDIUM 风险，逐次审批；goal/steps/budget，步骤动作枚举 navigate/read_page/click/fill/wait/verify）
  - `browser_task_get` / `browser_task_list` / `browser_task_pause` / `browser_task_resume`（含 accept_uncertain）/ `browser_task_cancel` / `browser_task_approve`（HIGH）/ `browser_task_get_result`
  - 预算字段：maxSteps / maxRuntimeSeconds / maxTabs / maxSnapshotBytes / maxRetriesPerStep / approvalWaitSeconds / maxConsecutiveFailures / maxPageReadBytes / maxDownloadBytes / maxModelTokens / maxCostMicrousd

## 结论

1. **BRT-01/04/05/06/11/14/16 的基座已存在，不重复开发。** 现有 Runtime 在任务状态机、预算一致性、审批令牌、URL 策略上完成度高于外部文档预期。
2. **真正的增量集中在两块：**
   - 可观测层（BRT-07/08/09/10）：这是 Chrome DevTools MCP 集成的核心价值区。WKWebView 无法提供 CDP 能力，必须走「独立 Chrome 实例 + DevTools MCP Adapter」路线，实施时顺带补齐 BRT-02 Provider 契约与 BRT-03 Adapter。
   - 闭环层（BRT-12/13）：依赖可观测层产出的 Evidence（Network Request ID、Console 错误、截图、commit SHA）接入现有 Run/Trace 与 Change Review 体系。
3. **集成硬约束：**
   - Tauri macOS 内嵌浏览器为 WKWebView，DevTools MCP 不能覆盖现有内嵌浏览器路径，仅作为独立调试后端并存。
   - 正式集成时固定经过测试的 chrome-devtools-mcp npm 版本，禁止 `@latest`。
   - CDP 调试端口不得暴露公网；`--isolated` 仅是临时用户目录，不等同企业级沙箱，多租户隔离仍依赖现有进程/文件/网络/凭据边界。
   - 工具权限分级沿用现有 risk_level + requires_approval + URL Policy 体系，不新增权限平面。

## 建议排期（插入既定里程碑之后）

前置：当前阶段仍按 B3-07-06 验收 → MAD-01~04 顺序推进，本计划不抢占其优先级。

| 档位 | 内容 | 说明 |
|------|------|------|
| 紧急修复（不属于 BRT） | 子资源出口绕过代理（验收报告第 6 项） | 安全缺口，优先于一切新能力 |
| 第一档 | BRT-02 契约冻结 + BRT-03 Chrome DevTools MCP Adapter + BRT-07 Console/Network Collector + BRT-08 Evidence Artifact | 纯增量接入，不改动现有 WKWebView Runtime |
| 第二档 | BRT-12 Browser QA Agent + BRT-13 Coding Agent 修复闭环 | 依赖第一档 Evidence 产出 |
| 延后 | BRT-09 Performance Trace、BRT-10 Heap Snapshot | 诊断类能力，价值确认后排期 |
| 延后 | BRT-14 DevTools Inspector UI | 属新工作台范畴，与「当前阶段不铺开新工作台」约束冲突 |
| 延后 | BRT-15 Playwright CI 接入、BRT-16 多 Agent 端到端 | 待闭环层稳定后收口 |

## 实施进展（2026-12-07）

| 项 | 状态 | 验证 |
|----|------|------|
| BRT-02 契约 + WKWebView 适配 | 已实现（`fbfdad1`） | provider 场景 6/6 |
| executor read_page 缺陷修复 | 已实现（`4319c79`） | 真实链路暴露并回归 |
| BRT-03 ChromeDevToolsProvider | 已实现（`7e5a160`） | chrome 场景（真实 Chrome + MCP 子进程） |
| BW-12 Chrome 出口强制 | 已实现（`750002e`）；WKWebView 应用侧不可关闭已实测定论 | 8 条内网子资源全部过代理；ivar 路线崩溃证伪 |
| BRT-04 任务级 Provider 选择 | 已实现（`33959c8`，迁移 V148） | provider-chrome 场景真实公网 3/3 |
| BRT-08 证据管线 | 已实现（`57fdbc7` + `738d9b7`） | **发布腿真实网关冒烟通过**：一次性测试租户 + 真实 run，Chrome 任务终态后 report.json（脱敏 Network/Console）与 screenshot.png（262KB，PNG 魔数）经 POST /api/artifacts 落库、按 run_id 可查、预签名下载校验完整；测试租户已清理无残留 |
| BRT-12 Browser QA Agent | 已实现（V149 + presets + artifact 内置工具） | 预设含 QA 角色（chrome_devtools 优先、证据交叉验证、逐条 PASS/FAIL）；artifact_list/artifact_read 接入 builtin 工具面（权限模型与 /api/artifacts 一致）；173 项相关测试通过 |
| BRT-13 Coding Agent 修复闭环 | 已实现（V150 + `fix_loop.py` + `POST /api/teams/{id}/fix-loops`） | 挂载层选定 Team 协作（委派链 MEDIUM 天花板排除 HIGH 写工具，Team 子 run 保留成员自身审批链）；QA 预设补 publish_artifact + qa-verdict 结论 schema；端点读 verdict→确定性任务图（t1 Coder 修复→t2 QA 回归）→回链源 run（execution.fix_loop.started）。真实网关验证：无 verdict/全 PASS 均 422；FAIL verdict 建队成功，fix 子任务因设备离线如实失败、regression 子 run 拒绝无证据判 PASS；内置 Team 随新租户 seed 自动补种；验证租户已清理 |

## 备注

- 本审计为静态代码核对 + 既有验收报告结论引用，未重新执行真实浏览器 E2E。
- 外部分析文档中的 BRT 清单为候选计划，本报告的逐项判定以其为准绳、以仓库实际代码为唯一事实来源。
