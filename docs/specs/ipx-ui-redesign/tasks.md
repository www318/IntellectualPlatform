# IPX UI/UX 重构实施任务

状态：已完成（第一轮）
规格：[spec.md](spec.md) · 验收：[checklist.md](checklist.md)

## T0 审计基线与证据

- [x] 新增 `scripts/ui_snapshot.mjs`：用 dev-only `playwright-core` + 本机 Chrome，
      Web（`http://localhost:5173/?demo=1`）21 视图 × 1440×900，
      工作台/AI 对话/知识库 × 1024×768 与 390×844；
      Desktop（`http://localhost:1420`）登录页 + 两模式全部视图 × 1440×900，代表性视图 × 1024×768
- [x] 截图输出 `docs/design/audit/2026-11-30/`；记录 console error 与失败请求
- [x] 新增 `docs/design/UI_AUDIT.md`：问题清单（file:line）+ 截图索引 + 严重度
- [x] 验证：脚本可重复执行；Web 演示模式无需后端登录；Desktop 用测试账户登录成功

## T1 设计权威文档

- [x] 新增 `docs/design/DESIGN_PHILOSOPHY.md`（Professional / Quiet / Precise + 6 条原则）
- [x] 新增 `docs/design/DESIGN_SYSTEM.md`（token 表、组件契约、决策优先级）
- [x] 新增 `docs/design/COLOR_TOKENS.md`、`TYPOGRAPHY.md`、`SPACING.md`
- [x] 新增 `docs/design/COMPONENT_RULES.md`、`UX_PATTERNS.md`
- [x] 新增 `docs/design/WEB_GUIDELINES.md`、`DESKTOP_GUIDELINES.md`
- [x] 验证：文档中的 token 与 §6 一致；每份文档有"禁止项"清单

## T2 Tokens 单一源与两端接入

- [x] 新增 `packages/design-tokens/tokens.css`（唯一源，含 §6.1 全部 token）
- [x] 新增 `scripts/sync_design_tokens.py`（`--check` 模式；生成文件带只读头）
- [x] 生成 `web/src/styles/tokens.css`；`web/src/main.tsx` 首行导入
- [x] 生成 `desktop/src/tokens.css`；`desktop/src/main.ts` 首行导入
- [x] 旧变量在两端保留别名映射，页面视觉不变
- [x] 验证：`python3 scripts/sync_design_tokens.py --check`；
      `cd web && npm run typecheck && npm run build`；
      `cd desktop && npm run typecheck && npm run build`

## T3 Web 共享原语

- [x] 新增 `web/src/components/ui.tsx`：PageHeader、Section、Toolbar、StatStrip、
      StatusChip、EmptyState、Skeleton、Dialog、Menu、Field
- [x] 新增 `web/src/styles/ui.css`：仅使用 `--ipx-*` token；按钮/输入/表格/chip/浮层
- [x] 迁移 1 个代表页面（工作台）验证原语，不改变数据逻辑
- [x] 验证：typecheck/build；1440/1024/390 截图无破版

## T4 Web 外壳与导航

- [x] `web/src/App.tsx`：4 组导航（§7.1）、移动抽屉、侧栏折叠、单一页面头部
- [x] `web/src/app.css`、`layout.css`、`content.css`：内容宽度 1280、间距/边框/阴影规范；
      删除渐变主按钮、品牌渐变容器、静态面板阴影
- [x] 更新 `HEADINGS` 用法：页面头部统一由原语渲染，删除卡片内重复标题
- [x] 验证：21 视图可达；键盘 Tab/焦点；390 宽度侧栏抽屉可开关

## T5 Desktop 外壳与命令面板

- [x] `desktop/index.html`：品牌 mark 去渐变；titlebar/statusbar 结构保持
- [x] `desktop/src/style.css`：shell/tokens 对齐；按钮、导航、chip、面板、状态栏统一样式
- [x] `desktop/src/main.ts`：导航渲染统一；命令面板覆盖 §7.2 动作并支持键盘
- [x] `desktop/src/modes.ts`、`inspector.ts`：分组与 Inspector 按视图裁剪
- [x] 验证：Tauri dev 窗口登录；⌘K 全键盘操作；折叠/Inspector 切换正常
      （已验证登录、任务中心、代码工作台文件树/编辑器/终端、Git 变更列表与 Diff、未跟踪文件丢弃确认；暂存、提交、分支切换、重命名、删除在临时 Git 仓库完整验证，真实仓库索引未改动；保存按钮 clean 态禁用正常）

## T6 Web 核心页面

- [x] 工作台 `web/src/components/HomePanel.tsx` + `pages/home.css`：StatStrip 替代装饰卡
- [x] AI 对话 `Workbench.tsx` + `pages/chat.css`：消息区/引用/运行状态统一
- [x] 数字员工 `Employees.tsx` + `pages/directory.css`：列表优先，表格规范
- [x] Agent 团队 `Teams.tsx` + `pages/collaboration.css`：成员/运行状态统一
- [x] 知识库 `Workspace.tsx`、`KnowledgeBaseDetail.tsx` + `pages/knowledge.css`：检索结果与引用
- [x] 验证：每页 1440/1024/390 截图；空/加载/错误态；typecheck/build

## T7 Web 管理区

- [x] `AdminWorkspace.tsx` 与 `pages/admin.css`：统一页头、Tab、表格、表单、空状态
- [x] 12 个管理页移除私有卡片/chip/空状态，改用共享原语
- [x] 验证：typescript/build；管理区全页面截图；键盘可达

## T8 Desktop 工作区视图

- [x] `views/dashboard.ts`、`views/chat.ts`、`views/tasks.ts`、`views/detail.ts`、`views/inbox.ts`、`views/agents.ts`、`views/knowledge.ts`
- [x] `views/admin.ts` 的统计/面板原语统一
- [x] 验证：Tauri 窗口逐页截图；空/加载/错误态；typecheck/build

## T9 Desktop 专业视图

- [x] `views/more.ts`、`harnesses.ts`、`mcp.ts`、`skills.ts`、`models.ts`、`workflows.ts`、`teams.ts`、`approvals.ts`、`devices.ts`、`monitor.ts`
- [x] `views/workspace.ts`：工具栏/面板/Tab/终端/搜索边框与空状态统一
- [x] 验证：逐页截图；1024 宽窗口；命令面板跳转；typecheck/build

## T10 验收与收尾

- [x] 全量截图矩阵（§12.1）+ `web-design-guidelines` 审查
- [x] 视觉清单（§12.2）逐项勾选；修复阻断项
- [x] 确认无 API/路由/数据逻辑变更；演示模式可用
- [x] 更新 `docs/progress.md`；清理测试账户/临时文件
      （测试账号保留于本地开发库用于复现截图；`/tmp` 工具目录与截图已清理）
- [x] 验证：`sync_design_tokens --check`、两端 typecheck/build、截图与 console 0 error
