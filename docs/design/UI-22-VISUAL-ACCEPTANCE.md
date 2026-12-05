# UI-22 — 产品级视觉验收

> 基线：`main` @ `cb841e9`（UI-21 跨工作台联动）。
> 本文记录全产品视觉验收的覆盖范围、基线指标、本轮修复、验收证据与受限项。
> 浏览器验收连接本机真实后端（`localhost:18000`）并注册一次性租户，不伪造业务数据；
> 空数据状态即真实默认状态。

## 1. 编号与范围

`docs/design/UI-19-AGENT-DIALOGUE-EXPERIENCE.md` 的路线图中，UI-21 为跨工作台联动，
**UI-22 为产品级视觉验收**。本轮不新增业务功能、不改后端、不重做设计系统。

覆盖：

| 维度 | 内容 |
| --- | --- |
| 视图 | 54 个可路由视图（含缺少 id 的详情页诚实空态） |
| 主题 | 明 / 暗两套 |
| 宽度 | 1440 / 1280 / 1024（<1280 自动收起 Inspector） |
| 设计令牌 | 颜色、字号、间距、圆角、阴影、层级（`tokens.css` + 桌面覆盖层） |
| 页面骨架 | `PageHead`、页头留白、标题字号与字重、正文基准 |
| 状态 | 空状态、错误状态、加载骨架、连接状态 |
| 布局 | 文档 / 面板横向溢出、表格与长文本换行、标签栏溢出 |
| 运行时 | 控制台 error、`pageerror` |

## 2. 审计方法

1. 只读盘点 `desktop/src/router.ts`、`desktop/src/app/dispatch.ts`、`desktop/src/app/shell/`
   与 5 个样式表（`tokens.css`、`style.css`、`herdr.css`、`enterprise.css`、
   `first-session.css`），确认令牌覆盖层与断点。
2. 用 Playwright Core + 本机 Chrome 做全视图扫描：每个视图读取页面标题、`h1` 字号、
   页头留白、正文基准、主题色、文档 / 面板横向溢出、溢出节点与控制台错误。
3. 对可疑项先写静态检查或回归用例，再修实现；最后运行 typecheck、全量单测与构建，
   并重跑扫描确认。

扫描脚本：`.screenshots/ui22-visual.mjs`；
溢出复现脚本：`.screenshots/ui22-tabs.mjs`（本地验收产物，不入库）。

## 3. 基线指标

修复前后两次扫描的稳定结果（明暗 × 三档宽度）：

| 指标 | 结果 |
| --- | --- |
| 页面标题 | 54/54 视图都有 `PageHead` 标题，无缺失 |
| `h1` 字号 | 全部 `20px`（明暗一致），字重 600 |
| 页头下留白 | 全部 `16px` |
| 正文基准 | `13px`；浅色 `#18202b`，暗色 `#e6ebf2` |
| 文档横向溢出 | 0 |
| 面板横向溢出 | 0 |
| 控制台 error / pageerror | 0 |
| 截图 | 2 主题 × (54 个 1440 + 14 个 1280 + 14 个 1024) = 164 张 |

扫描器曾标记 3 处「节点 `scrollWidth > clientWidth`」，逐一核对为**有意的单行省略**，
不是裁切缺陷：

- `agent-board`：`.agent-board-agent-copy small` / `.agent-card-meta > span`
  均为 `overflow: hidden; text-overflow: ellipsis; white-space: nowrap`；
- `skills`：`.task-sub` 同样是省略号单行；
- `tools`：`.cap-row-desc` 同样是省略号单行，完整说明在右侧详情面板。

## 4. 审计发现与修复

### 4.1 五处设计令牌未定义，样式声明被静默丢弃（已修复）

`style-guard.test.ts` 原先只校验「不得重定义语义色 / 字号阶梯」，没有校验
**引用的变量是否存在**。全量扫描 5 个样式表后，发现以下引用在整条回退链上都不存在，
浏览器会丢弃整条声明：

| 选择器 | 未定义变量 | 实际后果 |
| --- | --- | --- |
| `.ctx-tabs button.on`、`.ctx-attachment-label`、`.ctx-bill-summary strong`、`.ctx-bill-section-name`、`.ctx-receipt-label` 等 9 处 | `--ipx-ink-1` | 文本色声明失效，只能继承父级；代码块工具条与表头斑马纹的 `color-mix(... --ipx-ink-1 ...)` 整条失效，背景变透明 |
| `.ctx-bill-sections li`、`.ctx-receipt` | `--ipx-line-1` → `--line-1` | 两级回退都未定义，`border-color` 失效并回落到 `currentColor`，分隔线变成正文色、明显过重 |
| `.ws-browser-url` | `--font-mono` | `font` 简写整条失效，地址栏丢失 `11px` 等宽字体 |
| `.ws-review-history-open` | `--text` | `color` 声明失效，只能继承 |
| `.cr-finding-chip` | `--ipx-text` | `color` 声明失效，继承泳道容器的 `--ipx-muted`，在 `--ipx-surface-2` 上对比度偏低 |

修复：统一改为已存在的令牌，不新增令牌、不改视觉语言。

- `--ipx-ink-1` → `--ipx-ink`
- `--ipx-line-1` → `--ipx-line`
- `--font-mono` → `--ipx-mono`
- `--text` → `--ipx-ink`
- `--ipx-text` → `--ipx-ink-2`（Finding 胶囊的次文本层级）

新增护栏（`desktop/src/app/style-guard.test.ts`）：

> 平台样式引用的 CSS 变量必须已在 5 个样式表中定义，或带显式回退值。
> 带回退值的引用允许指向运行时注入变量（如 `--chat-width`、`--files-width`）。

修复前运行该用例的实际失败输出包含：

```
+ "herdr.css: --ipx-ink-1"  ×9
+ "herdr.css: --text"
+ "herdr.css: --line-1"
+ "enterprise.css: --ipx-text"
```

### 4.2 窄窗口下活动标签被右端按钮裁切（已修复）

标签栏 `.main-tabs-track` 是横向滚动容器，两端固定「页面」与「布局」按钮。
在 1024 宽度打开 8 个标签后切到「审查仪表盘」，活动标签被滚出可视区，
用户看不到当前页面是哪个：

| 指标 | 修复前 | 修复后 |
| --- | --- | --- |
| 轨道范围 | 210–917 | 210–917 |
| 活动标签范围 | 887–988 | 816–917 |
| `scrollLeft` | 0 | 71 |
| 活动标签完整可见 | 否 | 是 |

修复：`Shell` 在视图或标签集合变化后，计算活动标签与轨道的最小滚动增量
（`tabScrollDelta`），只调整 `.main-tabs-track` 的 `scrollLeft`，不触发页面滚动、
不改布局结构。

回归用例：`desktop/src/app/shell/tab-scroll.test.ts`（3 个用例：已可见不滚动、
右侧裁切向右滚、左侧裁切向左滚）。另用浏览器脚本复测上述四个指标。

## 5. 已核对、无需改动

| 检查点 | 结论 |
| --- | --- |
| 明暗主题 | 两套主题下页面基准、卡片、表格、空状态均可读；主题切换只改 `data-theme` 令牌 |
| 响应式 | 1024/1280 下 Inspector 自动收起，三档宽度均无文档 / 面板横向溢出 |
| 页面骨架 | 全视图统一 `PageHead`，标题 20/600、页头留白 16px |
| 空 / 错 / 加载态 | 统一走 `EmptyState` / `ErrorState` / `LoadingState`，未发现自制 spinner 或手写 `.empty` |
| 表格与长文本 | 长文本使用单行省略或 `overflow-wrap: anywhere`，未把表格撑宽 |
| 标签与按钮 | 标签 `role="tab"` + `aria-selected`，主按钮文字使用 `--ipx-on-brand`（UI-20 已修） |
| 焦点环 | 共享 `--ipx-focus` 双层焦点环；暗色使用对应底色 |
| 图标与状态 chip | 状态色只来自 `--ipx-ok/warn/danger/info` 及 `-soft`，未发现新增字面量语义色 |

## 6. 已记录但本轮未改

- **任务列表的标签文案**：`#/app/tasks` 按路由契约解析为视图 `task-detail`，主标签
  显示「任务详情」而页面标题是「任务中心」。这是布局 Schema 的标签语义，改动会影响
  持久化标签与菜单文案，沿用 UI-21 的记录，本轮不扩大改动面。
- **中英混排命名**：`Skills`、`Harness Center`、`Reviewer Trace`、`Finding` 等是既有
  产品命名或领域术语（与侧栏、标签、菜单一致），不是排版缺陷；统一翻译会改动导航
  Schema 与测试，本轮只记录。
- **数据密集型页面**：本轮使用真实后端的默认 / 空数据状态；有数据的布局分别由
  UI-19（对话）、UI-20（Change Review）、UI-21（联动）的夹具截图覆盖，不重复伪造。
- **语法高亮配色**：聊天代码块使用 GitHub 风格的固定配色，并配有暗色覆盖块；
  这是代码可读性所需的专用色板，不纳入语义色令牌。
- **大列表虚拟滚动**：未引入；当前数据规模可控，避免新增依赖。

## 7. 验收证据

在 `desktop/` 下执行：

```bash
npm run typecheck   # 通过
npm test -- --run   # 57 个文件 / 401 个用例全部通过（基线 56 / 397）
npm run build       # 通过
```

浏览器验收（修复后重跑）：

- 54 个视图 × 1440、14 个重点视图 × 1280/1024、明暗两套主题；
- 控制台 error / pageerror：**0**；
- 文档与面板横向溢出：**0**；
- 全视图 `h1` 20px、页头留白 16px：**54/54 一致**；
- 1024 宽度 8 个标签时活动标签完整可见（`scrollLeft=71`）；
- 截图目录：`.screenshots/ui22-visual/`（本地验收产物，不入库）。

## 8. 本轮涉及文件

- `desktop/src/herdr.css`（5 类未定义令牌改为已定义令牌）
- `desktop/src/enterprise.css`（`.cr-finding-chip` 文本色）
- `desktop/src/app/style-guard.test.ts`（新增「变量必须已定义或带回退」护栏）
- `desktop/src/app/shell/Shell.tsx`（活动标签滚入可视区）
- `desktop/src/app/shell/tab-scroll.ts`（最小滚动增量）
- `desktop/src/app/shell/tab-scroll.test.ts`（回归用例）
- `docs/design/UI-22-VISUAL-ACCEPTANCE.md`（本文）
