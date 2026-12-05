# IPX UI/UX 审计报告

日期：2026-11-30
范围：Web（21 视图）与 Desktop（Workspace 6 视图 + Professional 14 视图）
方法：Playwright + 本机 Chrome 实跑，52 张截图（1440×900 全量；Web 1024/390；Desktop 1024 代表性页面），console/pageerror 记录见 `audit/2026-11-30-baseline/diagnostics.json`（最终 0 错误）。
截图目录：`docs/design/audit/2026-11-30-baseline/`（编号即下表索引）。

## 1. 结论

IPX 的骨架已经具备真实产品能力：双模式 Desktop 外壳、命令面板、Inspector、完整的管理与执行视图、Web 演示模式。问题不在功能，而在**视觉系统失控**：三套 token、两套卡片语言、多种按钮与状态表达、装饰优先级高于信息层级。屏幕越大，问题越明显——内容被切成等权卡片，真正的数据与下一步动作反而被稀释。

改造应以"减法 + 统一"为主，而不是再设计一套更漂亮的卡片。

## 2. 阻断级问题（P0）

| # | 问题 | 证据 |
| --- | --- | --- |
| 1 | **390px 下 Web 导航破版**：侧栏变成横向滚动条，标签被截断（"Ager"），无抽屉/触发按钮 | 截图 25-27；`web/src/App.tsx:237-296`；`web/src/app.css` 侧栏无移动断点 |
| 2 | **三套设计 token 并行**：基础、content-v4、layout 各自定义颜色/圆角/间距 | `web/src/app.css:6-76`、`content.css:7-32`、`layout.css:4-10` |
| 3 | **卡片语言过重**：所有模块都是圆角卡片网格，且卡片内套卡片（任务卡、空状态、表单块） | 截图 01/05/06/21；`content.css:109-164`、`layout.css:51-56` |
| 4 | **渐变与投影滥用**：主按钮、品牌 mark、部分强调块使用渐变/彩色投影 | 截图 01/06；`app.css:141-203`；`desktop/src/style.css` 品牌与 `.btn.primary` |
| 5 | **页面标题重复**：页面级 H1 + 卡片内标题 + 眉题（eyebrow）叠加，层级被稀释 | 截图 36（"扩展中心 · 智能管理"）；`web/src/App.tsx:109-131` 与各页面自渲染标题并存 |

## 3. 高优先级问题（P1）

| # | 问题 | 证据 |
| --- | --- | --- |
| 6 | 内容画布 1760px，列表/表单/长文共用同一宽度，阅读与操作距离过长 | `web/src/layout.css:5`；截图 14/16 |
| 7 | 统计块滥用：Desktop 与 Web 都用 4 个等权大数字盒子，但多数指标不可行动 | 截图 29/36；`desktop/src/views/dashboard.ts:23-78` |
| 8 | 空状态带装饰图标、缺少下一步动作，整页留白无引导 | 截图 21/36；`web/src/content.tsx` EmptyHint 与各页私有空状态 |
| 9 | 状态语义分裂：Web 与 Desktop 的状态 chip 颜色/形状不同，风险等级与运行状态混用同一色板 | `web/src/content.css` chip 系列；`desktop/src/ui.ts:48-64` |
| 10 | 图标装饰化：导航之外的标题、统计、空状态、提示条都带图标 | 截图 01（"今日工作摘要"图标）、36（空状态图标） |
| 11 | Desktop sidebar/Web sidebar 视觉不同：字号、行高、激活态、badge 规则不一致 | 截图 01 vs 29；`web/src/app.css` 侧栏区、`desktop/src/style.css:256+` |
| 12 | Tabs/筛选器样式分裂：胶囊、下划线、按钮组三种形态并存 | 截图 06（胶囊筛选）、21（下划线 Tab）、05（胶囊 Tab） |
| 13 | 表格与列表行高、字号、分隔线不统一；不少"表格"实际是卡片列表 | 截图 21/45/48；`web/src/pages/admin.css`、`desktop/src/views/*` |
| 14 | 品牌蓝之外还使用 violet/cyan 作为装饰强调，无数据语义 | `web/src/app.css:39-41`、`desktop/src/style.css:47-49` |

## 4. 中优先级问题（P2）

| # | 问题 | 证据 |
| --- | --- | --- |
| 15 | 字号阶梯没有约束，页面标题 20/24/27px 混用 | `layout.css:30-40`（27px）与 `App.tsx` 标题表 |
| 16 | 字重使用 650/700，跨平台渲染不一致 | `app.css`、`style.css` 多处 |
| 17 | 圆角 10/12/16px 同时存在，层级无法通过圆角区分 | `app.css:54-59`、`style.css` radius scale |
| 18 | 动效缺少 reduced-motion 处理 | 全仓未见 `prefers-reduced-motion` |
| 19 | 命令面板只有 Desktop，Web 无等价入口；Desktop 面板样式与页面浮层不统一 | `desktop/src/main.ts` palette 相关逻辑 |
| 20 | Inspector 与主区重复展示任务/资源列表，未按视图裁剪 | `desktop/src/inspector.ts:80-142` |
| 21 | 数字未使用 tabular-nums，表格与统计列对齐不稳 | 全仓 |
| 22 | 加载/错误/空数据三态视觉不统一，错误多用 toast，页面本身无上下文 | 各页 `notify(...)` 分支 |

## 5. 分页面观察

### Web

- 工作台（01）：标题 27px + 蓝底摘要条 + 双栏卡片；CTA 清晰，但摘要条与统计为装饰服务。
- AI 对话（02）：三栏信息密度尚可，输入区与运行状态可用；卡片边框过多。
- 数字员工（03）：实体卡列表可读，但卡内再套 chip/图标，扫描效率低。
- Agent 团队（04）/ 协作运行（05）：任务链编号是**合理**的序列表达，应保留；外层卡片与右侧详情卡重复包裹。
- 知识库（06）：搜索、筛选、结果、详情四块并置，筛选用胶囊，按钮为渐变；结果空态大面积留白。
- 数据源/工作流/记忆/技能/MCP（09-13）：结构同质化，均为"统计行 + 列表卡"，缺少每类资源真正需要的操作入口。
- 审批/设备/监控（14-16）：可行动信息（风险、在线、失败率）被同等视觉权重的卡片稀释。
- 集成/模板/插件/情报（17-20）：表单与列表混排，标题层级不稳定。
- 设置（21）：内容稀疏，单卡片列表；页面主体利用率低。
- 390px（25-27）：**导航破版**，内容单列可用但操作区拥挤。

### Desktop

- 登录（28）：结构正确；品牌 mark 渐变、卡片投影与 Web 不一致。
- 工作台（29）：统计四宫格 + 发起任务 + 最近任务 + 右侧 Inspector，首屏信息密度低，0 值统计占最高权重。
- 需要你/任务/Agent/知识库（30-34）：列表可用，状态 chip 与 Web 不同；空态重复图标。
- 专业总览（35）：入口卡片网格，像导航页而非工作台。
- Harness Center（36）：眉题 + 大标题 + 三个统计盒 + 三张空卡；"扩展中心 · 智能管理"是典型 AI 装饰文案。
- 工具/Skills/模型（37-40）：表单与列表混排，缺少统一工具栏与表格行高。
- 工作流/运行/审批/设备/监控（41-47）：信息完整，但筛选、状态、空态的实现各不相同。
- 代码工作台（48）：功能最成熟，面板/Tab/终端具备工作台形态；边框与工具栏仍需统一。

## 6. 保留项（不要推倒重来）

- Desktop 双模式与 40/30px 外壳、228/296px 三栏结构。
- 命令面板、快捷键、Inspector 的存在价值（需要裁剪与重排，而不是删除）。
- Web 侧栏 21 个入口与现有视图划分（只重分组）。
- 协作运行的任务链编号、执行步骤时间线。
- `web/src/demo.ts` 演示模式（本轮已补齐 `/collaborations/:id` 与 `/intelligence/daily`，保证 21 视图可审计）。

## 7. 验收基线

- 改造前基线：52 张截图，`docs/design/audit/2026-11-30-baseline/`，console/pageerror = 0。
- 改造后终验：55 张截图，`docs/design/audit/2026-11-30/`，console/pageerror = 0；
  自动质量检查 86 项（H1 唯一、横向溢出、可见渐变、图标按钮标签、键盘焦点）problems = 0，
  见 `docs/design/audit/2026-11-30-final/quality.json`。
- 中间阶段：`2026-11-30-shell/`（外壳）、`2026-11-30-core/`（Web 核心页）、`2026-11-30-desktop/`（桌面视图）。
- 后续每阶段重跑 `node scripts/ui_snapshot.mjs` 与 `node scripts/ui_quality_checks.mjs` 对比。

## 8. UI-01 / UI-02 记录（2026-12-05）

范围：桌面端设计令牌层 + Desktop Shell。页面级重设计不在本轮。

已改：

- 令牌：`desktop/src/style.css` 新增桌面端覆盖块（Light + Dark 成对），补齐 14/16/22 字号层级、语义别名、控件与外壳尺寸令牌；字体改为本地打包的 Inter / JetBrains Mono。
- 外壳几何统一到 `desktop/src/first-session.css`（单一来源），删除 `style.css` 中重复且冲突的 `.window` / `.app-body` 定义。
- Inspector 删除四个与页面重复的区块（工作区、当前对象、打开的标签、本工作区页面），只保留布局与快捷键。
- Inspector 宽度改用独立存储键（默认 320，夹在 300–340），不再与对话面板宽度键共用。
- 侧栏第二段改为「工作区页面」，由 `modes.ts` 的真实页面派生，不再硬编码项目名或「最近访问」。
- 移除第二套导航（titlebar / left / right / bottom chrome rails）与 `data-chrome-pos` 状态。
- 品牌文案回退为 Pegasus。

未做（后续批次）：

- Agent 协作看板、Agent 指挥中心、Development 工作区、Change Review 的页面级重设计。
- `app/ui` 组件自身尺寸对齐到令牌。
- `scripts/ui_snapshot.mjs` 更新到新路由与新选择器。

已知限制：

- 截图验收走浏览器 dev server，Monaco 编辑器、终端、Git 面板与本地文件访问（Tauri 专属）未验证。
- Web 与 Desktop 色板不一致：桌面端色板只在桌面覆盖块里，共享源未改。

## 9. UI-06 记录（2026-12-05）

范围：Web 共享组件原语 + 按钮/表格统一。PhoneConsole（`.ph-*`）、导航与结构类图标按钮、页面级重设计不在本轮。

已改：

- `web/src/components/ui.tsx` 新增 `Button`（`variant` secondary/primary/ghost/danger，`size` md/sm/lg，`block`）、`TextButton`、`IconButton`、`Table` 轻封装。
- `Tabs` 补齐 roving `tabIndex` 与 ←/→/Home/End 键盘导航；`Dialog` 记录触发元素并在关闭时归还焦点，标题/描述改用 `aria-labelledby` / `aria-describedby`。
- 迁移 Web 主站全部 `ipx-button`、`button primary/subtle`、`cx-primary-button`、`cx-secondary-button`、`ipx-text-button`（含 `<label>` 伪按钮），保留 `doc-reindex`、`doc-acl`、`version-restore`、`cx-collaboration-button` 等布局类。
- 17 张 `div.ipx-table-wrap > table.ipx-table` 中的 14 张改为 `<Table>`；未包在 wrap 内的裸表格保持原样。
- 删除 `app.css` 的 `.button` 基类、`content.css` / `v1.css` / `app.css` 的 `.cx-*-button` 定义与页面级 30/34/38px 覆盖；页面选择器改用 `.ipx-button` / `.ipx-button.is-primary`。
- 按钮尺寸统一 28 / 24（sm）/ 32（lg）；`ui.css` 补 `.is-ghost`、`.is-large`、`.is-block` 与图标按钮焦点环。

验证：

- `npm --prefix web run typecheck` 与 `npm --prefix web run build` 通过。
- `node scripts/ui_snapshot.mjs`：Web 34 个视图 + 1024/390 响应式截图，关键页人工核对，无横向溢出或按钮文字截断。
- 暗色（`html[data-theme=dark]`）抽查任务、协作、知识库、自动化、审批、工作流、Agent 注册表、系统设置、集成、本地设备，console/pageerror = 0。

已知限制：

- 演示模式下「Token 与成本」页仍会因 `?demo=1` 未提供成本数据结构而报错空白，属既有演示数据缺口，与本轮组件改造无关。
- 旧 `.icon-button`、`.app-icon-button`、`.cx-files-button`、`.cx-directory-action` 等结构/导航类按钮本批未迁移。
