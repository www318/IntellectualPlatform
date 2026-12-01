# IPX Web 与 Desktop UI/UX 重构规格

更新日期：2026-11-30
状态：已实施（第一轮，验收见 `checklist.md`）

关联输入：
- 用户《IPX UI/UX Professional Redesign》需求
- 已安装 Skills：`frontend-design`、`impeccable`、`ui-ux-pro-max`、`web-design-guidelines`（`.trae/skills/`）
- 现有规格：`docs/specs/external-harness-and-worktree/spec.md`（本轮不改其后端能力）

## 1. 目标

把 IPX 的 Web 与 Desktop 从"多个 AI 生成的 Dashboard 拼接"改造成一个视觉与交互一致、信息密度合理、装饰克制、具备真实产品完成度的专业软件界面。

- 视觉方向：**Professional / Quiet / Precise**。
- 底色：Linear / Raycast 的克制与低装饰；吸收 VS Code 的工作台能力、Obsidian 的知识组织方式；只学原则，不复制外观。
- Web 与 Desktop 共享 Design Tokens 与组件契约，但各自保留符合平台习惯的布局与交互。
- 最终标准：里程碑页面能以实际运行截图通过设计审查，而不是只在 JSX/TS 层面"看起来合理"。

## 2. 非目标（本轮不做）

- 不修改任何后端 API、数据库、Agent/Run/Workflow 业务逻辑。
- 不删除、不合并任何现有视图与功能入口；只允许重整分组、命名与呈现。
- 不引入 Tailwind、shadcn/ui、Radix 等组件库或运行时 UI 依赖。
- 不新增 `packages/ui` 跨框架组件库：Web（React）与 Desktop（vanilla TS）各自维护薄原语层，共享源只有 tokens 与规范文档。
- 不做暗色主题、移动端独立应用、国际化。
- 不做像素级品牌重设计（Logo 资产不变，但不允许在 UI 中给 Logo 加渐变容器或投影）。

## 3. 已确认决策

| 决策项 | 结论 |
| --- | --- |
| 改造端 | Web + Desktop 并行建立设计系统，再分别重构 |
| 视觉方向 | 融合型：Linear/Raycast 为底色 + VS Code 工作台 + Obsidian 知识组织 |
| 起步范围 | 先完成审计与分阶段计划，经批准后才改页面代码 |
| Skills | 四个全部安装并纳入工作流；冲突时以 `docs/design/DESIGN_SYSTEM.md` 为最高权威 |
| 设计规范位置 | `docs/design/`（9 份文档 + 审计报告） |
| Tokens 位置 | `packages/design-tokens/tokens.css` 为唯一源，同步到两端（见 §6.1） |

## 4. 现状审计（已核对证据）

### 4.1 Web

- **三套并行 token 层**：`web/src/app.css:6-76`（基础）、`web/src/content.css:7-32`（content-v4 局部变量）、`web/src/layout.css:4-10`（页面节奏变量）。三处重复定义颜色、圆角、间距，已经出现语义漂移风险。
- **容器策略不统一**：`layout.css:5` 把内容最大宽度设为 `1760px`，而页面内又各自使用不同栅格与卡片组合；长行文本与宽表格混在同一画布。
- **卡片语言过重**：`content.css:109-164` 的 `.cx-panel` 体系 + `layout.css:51-56` 的统一圆角/阴影，导致所有页面都是"圆角卡片堆叠"；`app.css:141-203` 的主按钮使用渐变和多层阴影。
- **信息架构**：`App.tsx:49-77` 有 21 个导航项、3 个分组；工作空间与管理区存在同类入口（Agent、知识、运行监控等）分散在不同语义组；`App.tsx:109-131` 定义了页面标题表，但多数页面自行渲染标题，标题层级不一致。
- **可复用的商品化能力缺失**：空状态、工具栏、状态 chip、表格、筛选器在各页面重复实现，类名分裂（`.cx-*`、`.home-*`、`pages/*.css`）。
- **审计可用性**：`web/src/demo.ts` 提供 `?demo=1` 全页面演示数据，可作为无后端截图基线。

### 4.2 Desktop

- **token 已集中但未约束**：`desktop/src/style.css:2-64` 定义了完整变量，但页面内仍大量硬编码颜色/尺寸；品牌 mark 与主按钮使用渐变（`style.css` 品牌区与 `.btn.primary`）。
- **外壳**：`style.css:137-153` 为 40px titlebar + 30px statusbar；`style.css:256-276` 为 228px sidebar + 296px inspector，支持折叠。结构本身符合工作台方向，问题在视觉表达与组件一致性。
- **双模式导航**：`desktop/src/modes.ts:43-109` 的 Workspace/Professional 分组合理，但导航项、分组标题、badge 的视觉与 Web 完全不同，两端无法形成同一产品感。
- **页面模板分裂**：`views/dashboard.ts:23-78` 使用统计卡 + 最近任务 + 资源侧栏；`views/harnesses.ts`、`views/skills.ts`、`views/mcp.ts` 又各自定义 `admin-block`、表格、表单与空状态；`ui.ts:48-64` 仅统一了状态 chip。
- **Inspector**：`inspector.ts:80-142` 承担服务状态、租户、最近任务、快捷入口，信息有价值，但与主区重复且缺少按视图裁剪。

### 4.3 共同问题（对应用户的"AI 味"判断）

1. 渐变、Glow、品牌投影出现在按钮/Logo/激活态。
2. 所有模块套用同一套圆角卡片 + 统计数字模板。
3. 标题前装饰图标、无功能图标、无意义统计。
4. 字体层级靠字号堆叠，缺少 11/12/13/15/20 的稳定阶梯。
5. 状态色、风险色、数据色没有统一语义。
6. Web 与 Desktop 像同一网页的两个尺寸，而不是两个产品端。

## 5. 设计权威与 Skills 工作流

设计决策链（冲突时自上而下）：

```
docs/design/DESIGN_PHILOSOPHY.md
  → DESIGN_SYSTEM.md（含 tokens / 组件契约）
  → WEB_GUIDELINES.md / DESKTOP_GUIDELINES.md
  → 页面实现
  → Playwright 截图验收 + web-design-guidelines 审查
```

Skills 使用规则：

| Skill | 使用时机 | 约束 |
| --- | --- | --- |
| `frontend-design` | 新页面或重构前确定视觉方向 | 不采用其"每页追求独特视觉"的建议；IPX 需要跨页一致 |
| `impeccable` | 现有页面审计与打磨 | 以其审查清单为输入，不照搬其示例风格 |
| `ui-ux-pro-max` | token、组件模式、UX 规则查询 | 只取与 IPX 方向一致的条目，禁止引入其推荐的外部组件库 |
| `web-design-guidelines` | 每个阶段结束后的可用性/无障碍检查 | 只报告可证实问题，不为了规则而改业务 |

固定流程（每个模块）：产品分析 → 2-3 个参考产品对应页面分析 → 结构与线框决策 → 使用共享原语实现 → 浏览器截图验收 → 设计审查并修正。

## 6. 设计语言规范

### 6.1 Design Tokens

唯一源文件：`packages/design-tokens/tokens.css`。
同步方式：新增 `scripts/sync_design_tokens.py`，将源文件复制为：
- `web/src/styles/tokens.css`（由 `web/src/main.tsx` 首先导入）
- `desktop/src/tokens.css`（由 `desktop/src/main.ts` 首先导入）

生成文件顶部标注 `/* generated from packages/design-tokens/tokens.css — do not edit */`；脚本支持 `--check`，不一致时返回非零。两端旧变量在迁移期保留别名，页面改造完成后删除未使用别名。

核心 token（最终值）：

| 类别 | Token | 值 |
| --- | --- | --- |
| 画布 | `--ipx-bg` | `#F5F6F8` |
| 表面 | `--ipx-surface` | `#FFFFFF` |
| 次级表面 | `--ipx-surface-2` | `#FAFBFC` |
| 边框 | `--ipx-line` | `#E4E7EC` |
| 强边框 | `--ipx-line-strong` | `#D0D5DD` |
| 主文本 | `--ipx-ink` | `#101828` |
| 次文本 | `--ipx-ink-2` | `#344054` |
| 三级文本 | `--ipx-ink-3` | `#475467` |
| 弱文本 | `--ipx-muted` | `#667085` |
| 极弱文本 | `--ipx-muted-2` | `#98A2B3` |
| 品牌 | `--ipx-brand` | `#2563EB` |
| 品牌悬停 | `--ipx-brand-hover` | `#1D4ED8` |
| 品牌按下 | `--ipx-brand-active` | `#1E40AF` |
| 品牌浅底 | `--ipx-brand-soft` | `#EEF4FF` |
| 品牌浅线 | `--ipx-brand-line` | `#C7D7FE` |
| 成功 | `--ipx-ok` / `--ipx-ok-soft` | `#067647` / `#ECFDF3` |
| 警告 | `--ipx-warn` / `--ipx-warn-soft` | `#B54708` / `#FFFAEB` |
| 危险 | `--ipx-danger` / `--ipx-danger-soft` | `#B42318` / `#FEF3F2` |
| 信息 | `--ipx-info` / `--ipx-info-soft` | `#175CD3` / `#EFF8FF` |
| 数据序列 | `--ipx-data-1..4` | `#2563EB` `#0E9384` `#B54708` `#475467` |
| 焦点环 | `--ipx-focus` | `0 0 0 2px #FFFFFF, 0 0 0 4px rgba(37,99,235,.45)` |

尺度：
- 间距：`--ipx-space-1..10` = 4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48 / 64。
- 圆角：`--ipx-radius-xs 4px`、`sm 6px`、`md 8px`、`lg 10px`（仅浮层/对话框）。禁止 12/16px 卡片圆角。
- 阴影：仅 `--ipx-shadow-overlay: 0 12px 32px -12px rgba(16,24,40,.18)`，用于 dialog/dropdown/command palette。静态面板只用 1px 边框，不加阴影。
- 层级：`--ipx-z-sticky 10`、`--ipx-z-overlay 100`、`--ipx-z-toast 200`、`--ipx-z-command 300`。

### 6.2 字体与排版

- 字体：`-apple-system, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif`；等宽：`ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace`。
- 字号阶梯：11（标签/辅助）、12（控件与次要信息）、13（正文）、15（区块标题）、20（页面标题）、24（仅登录/欢迎首屏）。行高：UI 1.4，长文 1.65。
- 字重：400 / 500 / 600；不使用 650/700 以外的自定义字重。
- 数字：统计值与表格数字使用 `font-variant-numeric: tabular-nums`。
- 禁止：全大写英文分组标签、加宽字距、标题里的单字变色、每段标题上方的小眉题（eyebrow）。

### 6.3 动效

- 只做状态响应：hover 120ms、展开/浮层 160ms、`ease-out`。
- 禁止页面级 fade-and-slide 入场、卡片逐条出现、持续 Glow。
- `prefers-reduced-motion: reduce` 时移除过渡。

### 6.4 图标与文案

- 图标 16px、stroke 1.5；只用于导航与明确动作；标题、统计卡、空状态不得使用装饰图标。
- 纯图标按钮必须有 `aria-label` 与 tooltip。
- 文案：句首大写/中文正常书写；按钮用动词（"保存配置"）；错误说明发生了什么与如何修复；空状态给出下一步动作。

## 7. 信息架构

### 7.1 Web 导航（保留 21 个入口，4 组）

| 分组 | 入口 |
| --- | --- |
| 工作 | 工作台、AI 对话、数字员工、Agent 团队、协作运行 |
| 知识 | 知识库、工作区、交付产物 |
| 自动化 | 数据源、工作流、长期记忆、技能中心、MCP 市场、插件管理 |
| 管理 | 审批中心、本地设备、运行监控、集成配置、模板管理、每日情报、系统设置 |

- 分组标题 11px / 500 / `--ipx-muted`，不使用大写与字距。
- 激活态：`--ipx-brand-soft` 背景 + 2px 左侧标记 + `--ipx-brand-active` 文本，不使用渐变或阴影。
- 折叠宽度 56px，仅显示图标；折叠按钮保留在侧栏底部。

### 7.2 Desktop 导航

- 保留 Workspace / Professional 双模式与全部入口。
- 导航项、分组标签、badge、运行状态统一使用共享 token 与同一组件结构。
- 命令面板 `⌘K` 必须覆盖：全部视图跳转、新建对话、刷新数据、切换模式、折叠侧栏/Inspector。

### 7.3 页面头部标准

每个页面只有一个 H1：20px/600，副标题 12px `--ipx-muted`，主操作在右；不再在卡片内重复页面标题。无副标题的页面（如工作台）使用一句状态摘要，不放大标题。

## 8. 组件契约

两端分别实现，行为与视觉参数一致；Desktop 用模板函数，Web 用 React 组件。

| 组件 | 规格 |
| --- | --- |
| Button | 28px 高（sm 24px、lg 32px）；padding 0 10/12px；radius 6；primary 实色 `--ipx-brand`，无渐变；secondary 白底 + 1px `--ipx-line-strong`；ghost 透明；禁用 40% 透明度；focus 用 `--ipx-focus` |
| Input / Select / Textarea | 30px 高（textarea 自适应）；radius 6；边框 `--ipx-line-strong`；focus 边框品牌色 + 焦点环；错误态边框危险色并附 11px 说明 |
| Dialog | 最大宽 520px；radius 10；仅浮层阴影；标题 15px/600；底部动作右对齐；焦点锁定与 Esc 关闭 |
| Dropdown | 最小宽 160px；行高 32px；radius 8；浮层阴影；键盘上下选择 |
| Tooltip | 200ms 延迟；深色 `#101828`；11px；不承载关键信息 |
| Tabs | 底部 1px 指示条 2px 品牌色；高 32px；不使用胶囊底色 |
| Table | 行高 36px；表头 11px `--ipx-muted` + 1px 底边；数字右对齐；hover 行 `--ipx-surface-2`；无外卡片阴影 |
| Sidebar / Nav | 见 §7；分组间距 16px；条目高 30px |
| Command Palette | 560px 宽；输入 36px；结果行 34px；分组标签 11px；底部快捷键提示 11px |
| StatusIndicator | 圆点 6px + 11px 文本；颜色仅语义四类；不使用发光外圈 |
| EmptyState | 无大图标；15px 标题 + 12px 说明 + 一个主操作；容器 padding 32px |
| Section / Panel | 1px 边框 + 白底 + radius 8；头部 padding 12px 16px；禁止面板内再套面板（用分隔线或次级背景） |
| StatStrip | 横向排布，数字 20px tabular，标签 11px；仅展示可行动指标；最多 4 项；不使用独立卡片 |
| DataViz | 使用 `--ipx-data-*`；网格线 `--ipx-line`；轴标签 11px；禁止渐变填充与装饰性图表 |

## 9. Web 端规范

- 应用外壳：侧栏 224px（折叠 56px）+ 主区；`<900px` 侧栏变为抽屉，新增 48px 移动顶栏（菜单按钮 + 当前页标题）。
- 主区：padding `24px 28px 40px`；内容最大宽度 **1280px**；栅格间距 24px；页面头部下方 24px。
- 表单/详情页宽度：720px；列表页全宽；禁止 1760px 级别的内容铺满。
- 删除静态面板阴影；统一 `--ipx-line` 边框。
- 迁移顺序：先共享原语，再逐页替换；每页替换后删除该页私有 token 与重复空状态。

## 10. Desktop 端规范

- 保留 40px titlebar、30px statusbar、228px sidebar、296px inspector 与折叠能力；不做无意义尺寸调整。
- 视觉：白/浅灰表面 + 1px 分隔线；titlebar 与 statusbar 使用 `--ipx-surface-2`；去掉品牌 mark 渐变与按钮渐变。
- 主区：页面头部同 §7.3；列表/表格优先于卡片；统计改为 StatStrip。
- Inspector：按视图裁剪内容；无相关内容时显示一句说明 + 一个动作，不再重复主区列表。
- 命令面板重构为统一浮层组件（遮罩、焦点锁定、Esc、上下键、Enter）。
- 工作区（代码工作台）保留面板/Tab/终端/浏览器/搜索能力，只统一边框、工具栏、空状态与状态色。

## 11. 分阶段实施

- **P0 审计基线**：Playwright 截图矩阵 + `docs/design/UI_AUDIT.md`（不改页面代码）。
- **P1 设计权威**：`docs/design/` 9 份文档；`packages/design-tokens/tokens.css`；同步脚本；两端接入 tokens（旧变量别名，无视觉破坏）。
- **P2 Web 外壳与导航**：`App.tsx`、`app.css`、`layout.css`、`content.css`；4 组导航；移动抽屉；页面头部统一。
- **P3 Desktop 外壳与导航**：`index.html`、`style.css`、`main.ts`、`modes.ts`、`inspector.ts`；命令面板统一。
- **P4 Web 核心页面**：工作台、AI 对话、数字员工、Agent 团队、知识库。
- **P5 Web 管理区**：AdminWorkspace 与 12 个管理页。
- **P6 Desktop 工作区视图**：dashboard、chat、tasks、detail、inbox、agents、knowledge。
- **P7 Desktop 专业视图**：more、harnesses、mcp、skills、models、workflows、teams、approvals、devices、monitor、workspace。
- **P8 验收**：全页面截图矩阵、键盘/焦点、空/加载/错误态、Web/Desktop 一致性审查、清理临时测试数据。

每个阶段独立提交、独立验收；上一阶段未通过不进入下一阶段。

## 12. 验证与验收

### 12.1 自动检查

- `cd web && npm run typecheck && npm run build`
- `cd desktop && npm run typecheck && npm run build`
- `python3 scripts/sync_design_tokens.py --check`
- `node scripts/ui_snapshot.mjs`（新增，dev-only `playwright-core`，使用本机 Chrome）输出到 `docs/design/audit/<date>/`：
  - Web `?demo=1`：21 个视图 × 1440×900；工作台/AI 对话/知识库 × 1024×768、390×844。
  - Desktop：登录页 + 两种模式全部视图 × 1440×900；代表性视图 × 1024×768。
  - 记录 console error 与失败请求，必须为 0（演示模式接口除外）。
- `web-design-guidelines` 审查：每阶段对改动文件输出 `file:line` 问题清单，修复阻断项。

### 12.2 视觉与交互验收清单

- 无渐变背景/按钮/Logo 容器、无 Glow、无静态阴影、无卡片嵌套。
- 标题不重复、无装饰图标、无 eyebrow、无全大写分组标签。
- 同一语义的状态色、按钮、chip、表格、空状态在两端一致。
- 1440/1024/390 无横向滚动；桌面窗口 1024 宽时 shell 不破版。
- 键盘：Tab 顺序合理、焦点可见、命令面板可全键盘操作、Dialog 焦点锁定。
- 加载/空/错误/运行中状态均有明确视觉与下一步动作。
- 信息密度：列表页首屏可见 ≥ 8 行任务或 ≥ 6 个实体；不再用 4 张大统计卡占满首屏。

### 12.3 不允许的回归

- 不改变 API 调用、路由 hash、状态管理、数据字段。
- 不删除视图、按钮或功能。
- `web/src/demo.ts` 的演示路由保持可用，供设计验收。

## 13. 风险与回滚

| 风险 | 缓解 |
| --- | --- |
| 两端 CSS 体量大，一次性替换导致回归 | 分阶段、逐视图；旧 token 别名保留；每阶段截图对比 |
| Web 21 个视图工作量失控 | 先外壳与核心页，管理区按 AdminWorkspace 统一改造，单页只做映射 |
| Desktop 依赖 Tauri API，浏览器预览缺失能力 | 验收用 Tauri dev 窗口为主、浏览器截图作结构参考；工作区页单独手工验收 |
| Skills 规则互相冲突 | `DESIGN_SYSTEM.md` 为最高权威，冲突项写入文档并禁用该条建议 |
| 截图基线体积过大 | 只保留每阶段代表性截图；全量产物放 `docs/design/audit/` 并在 `.gitignore` 中排除原始批量图 |

回滚：每阶段独立提交；视觉层改动可通过还原对应提交回退，不涉及数据迁移。
