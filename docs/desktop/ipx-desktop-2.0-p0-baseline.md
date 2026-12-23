# IPX Desktop 2.0 — P0 工程验收基线

日期：2026-12-15。阶段：**P0 / 阶段 0 工程审计**。方案见 [IPX Desktop 2.0 — Unified AI Workspace](ipx-desktop-2.0-plan.md)；依赖、CSS 冲突、API/权限深审计见 [P0 深审计](ipx-desktop-2.0-p0-deep-audit.md)。

**结论：本地工程基线可复验通过；GitHub Actions 基线仍未通过，原因是外部计费阻塞而不是代码步骤失败。P0 不宣布完整通过，P1 之前需要恢复 Actions 并重跑。**

## 1. 分支与范围

- PR：[www318/IntellectualPlatform#2](https://github.com/www318/IntellectualPlatform/pull/2)（draft，OPEN）。
- 分支：`codex/ipx-desktop-visual-refresh`；HEAD：`b32d3f8d10c74d50a6053618ef7323f87bace872`；base：`main`。
- PR 声明修改 8 个文件：品牌 i18n/主题色、桌面产品名与窗口标题、`herdr-19-ipx-refresh.css`、`main.tsx` 引入、登录页品牌、Shell 品牌副标题、style guard allowlist。
- 审计在已有 PR 分支上进行；本轮没有修改运行时代码，也没有合并、改写 PR 或改 Draft 状态。

## 2. 页面与路由清单

- 源：[`desktop/src/modes.ts`](../../desktop/src/modes.ts) 的 `WORKSPACES`；生成结果：[`ipx-desktop-2.0-page-inventory.md`](ipx-desktop-2.0-page-inventory.md)；结构化副本：`build/desktop/qa/desktop-2.0/p0/page-inventory.json`。
- 实际：**59 个唯一 view** = 47 个左侧菜单项 + 12 个 detail view；5 个工作区。分布：

| 工作区 | view | 菜单 | detail |
|---|---:|---:|---:|
| Agent 工作区 | 12 | 11 | 1 |
| 开发工作区 | 15 | 5 | 10 |
| 知识工作区 | 8 | 8 | 0 |
| 集成工作区 | 14 | 13 | 1 |
| 企业管理 | 10 | 10 | 0 |
| **合计** | **59** | **47** | **12** |

- `desktop/src/modes.ts:83` 的英文注释写 "56 个 route views"，与同文件实际定义（59）不一致。以实际 `WORKSPACES` 为准；这是待清理的文档债务。
- 清单里的 `detail` 来自 `WorkspaceItem.detail === true`。detail view 不进左侧菜单，但仍可经命令面板、标签、页面内跳转到达。
- `availability:"planned"` 只有 A2A 与实验（experiments）两项；其余 57 个 view 被标为 available。**available 只表示菜单可到达，不等于已接通、已集成或已验证。**

## 3. GitHub Actions 基线

- PR head 的 workflow `IPX CI`（[Actions run 22298804347](https://github.com/www318/IntellectualPlatform/actions/runs/22298804347)）：**completed / failure**，同一 workflow 在 `main` 上也 failure。
- 截图/JSON 检查：**13 个 job 全部未执行步骤（steps 为空）、在数秒内 failure**。包括 `k8s manifests`、`native` 等；没有代码失败日志可用来判断测试。
- Actions 的注解说明 job 未启动是因为账户近期付款失败/计费问题；这是仓库 owner 需要在 GitHub Billing 处理的外部条件，不是仓库代码修补项，也没有在本次交付中绕过或忽略。
- 处置：保留 blocker 记录；不计为 CI 绿灯；待 Actions 恢复后重跑同一 head。不能用 `main` 的旧绿灯替代本次 PR head 的 CI 结论。

## 4. 本地工程验收

全部在 PR 分支 `codex/ipx-desktop-visual-refresh` @ b32d3f8 上运行；原始输出已保存在 `build/desktop/qa/desktop-2.0/p0/`（该目录按本仓库惯例不入 Git）。

| 闸门 | 命令 | 结果 | 证据 |
|---|---|---|---|
| 前端生产构建 | `cd desktop && npm run build` | 通过（13.73s）；大 chunk 警告，不阻断 | `npm-build.log` |
| 前端组件测试 | `cd desktop && npm test` | **72 test files / 487 tests passed**（4.80s） | `npm-test.log` |
| Rust 全 targets 检查 | `cargo check --locked --all-targets` | 通过（17.78s）；有 warning，无 error | `cargo-check.log` |
| Rust 库测试 | `cargo test --locked` | **200 passed / 0 failed / 0 ignored**（7.96s） | `cargo-test.log` |
| 原生 app 构建 | `cd desktop && npm run tauri -- build --bundles app` | 通过；release 构建 34.21s；`target/release/bundle/macos/IPX.app` 26.85 MiB | `native-tauri-build.log` |
| 原生启动 | 打开新建的 `IPX.app` | 进程启动，真实窗口标题 `IPX · Enterprise AI Workspace`，1440×900（CUA window id 8638） | 两个 `native-startup-*.png` |

原生启动的补充边界：打开后首先弹出既有功能的“恢复上次工作”（两条历史任务，来自 19:00 的测试数据，第一条为“需要决定：上次操作可能已经执行”）。点击“暂不恢复”后进入 `开发工作区 / 代码工作台`，品牌、侧栏、状态栏与测试数据真实加载；没有因为弹窗或启动而崩溃。此证据是**原生启动 smoke**，不是完整桌面 E2E，不宣称恢复交互已验证。启动完成截图：

- 1440×900：`native-startup-1440x900.png`，sha256 `f8a35ba2a963cd4f8f29af2d90f5c962ef4f8c4d199dcc81b16b697f6fe1a136`
- 启动恢复提示：`native-startup-recovery-prompt-1440x900.png`，sha256 `c8404ee6e5d75d67cdbabb2668cad99a6a66b897a8f78629a2049cdd94fdce7f`

## 5. CSS 与样式护栏审计

### 5.1 样式体量

`desktop/src/` 共 **42 个 CSS 文件、24,769 行**（含 tokens、style-01…15、herdr-01…19、herdr.css、enterprise、first-session 等）。

`desktop/src/herdr-19-ipx-refresh.css`（PR #2 新文件，674 行）：

- 当前是覆盖式 refresh 层，`main.tsx` 最后引入；样式以 `.window` / `.login-screen` 作用域覆盖，定义 30 个 custom property，使用 200 次 `var(--ipx-*)`。
- 唯一引用的 4 个外部 token `--ipx-duration-fast`、`--ipx-ease-out`、`--ipx-on-brand`、`--ipx-shadow-xs` 均已在全局 CSS 定义；没有悬空 `var()` 定义。
- 它的定位符合计划中的“过渡视觉层”，**不能作为 Design System 的最终归宿**；P1 必须收敛成统一 tokens + 组件 + 工作台样式，不接受继续叠加 n 个页面专用 CSS。

### 5.2 解析/选择器有效性

- 用 PostCSS 解析 herdr-19：**0 个 parse error**，209 条规则、536 个声明（拆开 selector list 后 250 个选择器）。
- 用 Chromium 在 Vite dev（127.0.0.1:1420，1440×900）遍历 **53 个可达路线/状态**，读取对应的 `<style data-vite-dev-id>` CSSOM；逐个 `querySelectorAll` 验证：**invalid = 0**；147 个选择器在至少一个静态状态匹配，103 个静态导航未匹配。
- “never matched”**不是无效 CSS**：它包含 `:hover`/`:focus`/`:disabled` 等交互状态、Dialog/空态/错误态、以及只在 Tauri WebView 出现的桌面专用结构。因此本轮只判“语法/selector 可解析、可安全注册”，不把它们计作死样式。
- 53 状态之外仍未测：真实鼠标 hover、菜单展开、Dialog、报错/Skeleton、原生桌面才有的元素、窄屏/深色/所有 Tauri WebView。这些仍是 P1/P5 的覆盖缺口。
- 原始数据：`build/desktop/qa/desktop-2.0/p0/css-validity-53-states.json`（sha256 `f469466b899bfafc657672563262e40b4ed44afb4ab314fc82015ecb61626c7f`），驱动脚本同名 `.cjs`。

### 5.3 浏览器 console 的 404

导航中唯一 console 错误为 `GET /api/projects/da33b53e-4c43-4028-a132-047ab504dcac/repository` 404。已定位：

- `desktop/src/app/pages/ProjectsPage.tsx:84-87` 对 repository 请求 `.catch(...)` 且当 `ApiError.status === 404` 时返回 `null`；
- `services/api/routers/projects.py:324-325` 在未绑定 repository 时抛 `HTTPException(404, "Project repository is not bound")`。

即未绑定仓库项目的预期 404，被 UI 正确吸收；列表/页面可用。它属于 console 噪声与页面错误态需要更明确的 UX 提示，不是 P0 后端缺陷。

### 5.4 style-guard

`desktop/src/style-guard.test.ts` 已覆盖：禁止 app 引入 `mount.css` 之外的样式；限定 source CSS allowlist（含 herdr-19）；禁止应用样式使用 `rx-` 前缀；禁止 platform CSS 重定义语义色/关键字号；要求 `var()` 已定义或有回退；禁止 `app/ui` literal color；禁止 empty state 使用 page-head 类。本地 `npm test` 通过意味着这些护栏仍成立；P1 修改 token/组件时要继续扩展而不是削弱它（本报告不修改护栏）。

## 6. 已确认的技术债 / 待办

1. **CI 无法执行**：外部计费 blocker；需 owner 恢复后重跑，现阶段不能把 P0 判为完整通过。
2. `modes.ts:83` 注释“56 个路由视图” vs 实际 59 → 修正注释并加源一致性检查（P1 前）。
3. `NavItem.availability` 只有 `available | planned`，`desktop/src/app/pages/MorePage.tsx:48-49` 仍 `item.availability === "planned" ? "规划中" : "可用"`；没有 UI ready / backend ready / integrated / functional / verified 的状态模型。符合方案中的“功能状态不能二值化”债务，留待状态模型重构。
4. 42 个 CSS 文件 / 24,769 行与覆盖式 `herdr-19-ipx-refresh.css` 仍是 Design System 前的历史包袱；本轮仅审计不改样式。
5. 53 状态自动化只走 headless Chrome + Vite，不是完整 Tauri WebView/真实键盘与状态覆盖；首屏恢复弹窗和真实数据仍含测试残留，不能当作干净演示数据。
6. 大 bundle chunk 警告在 P0 只记录阈值/入口问题，P5 性能验证时处理。

## 7. 任务 DAG（阶段 0 产出，待执行）

```mermaid
flowchart LR
  P0["P0 工程验收<br/>页面清单/本地闸门"] --> P1["P1 Design System<br/>tokens · light/dark · 组件"]
  P1 --> P2["P2 Agent Command Center<br/>Shell · 五区 · DAG"]
  P2 --> P3["P3 Development + Knowledge"]
  P3 --> P4["P4 Agent Platform + Enterprise + Automation"]
  P4 --> P5["P5 Release<br/>E2E · 安全 · 性能 · macOS 安装包"]
```

已满足：页面/路由清单、CSS 解析与选择器审计、本地 build/test/Rust/原生启动 smoke、Actions 失败归因；2026-12-15 深审计补齐组件依赖图、CSS 冲突来源、API 与权限静态映射和可重复生成脚本（`desktop/scripts/audit-desktop-2.0.mjs`、`scripts/audit_desktop_permissions.py`）。

仍未满足（P0 退出前）：GitHub Actions 需 owner 恢复计费后在同一 head 重跑；深审计已补齐 P0 本地产出物，**不能因为本地测试全绿而跳过 Actions 结论**。

## 8. 边界

- 不宣称 P1 已开始或完成；没有修改 token、组件、CSS 或业务页面。
- 不宣称 PR #2 已可合并或 2.0 已完成；PR 仍是 Draft。
- 上述构建/测试是 PR head 基线的本地证据，不是 GitHub Actions 绿灯，也不是 macOS 实机性能/安全/安装升级结论。
