# IPX UI/UX 重构验收清单

规格：[spec.md](spec.md) · 任务：[tasks.md](tasks.md)
结果：第一轮验收通过（2026-11-30）。证据见 `docs/design/audit/2026-11-30/` 与 `quality.json`（problems=0）。

## C0 审计基线

- [x] 52 张基线截图（Web 21 视图 + 响应式；Desktop 登录 + 两模式全视图 + 1024 代表性页面）
- [x] `docs/design/audit/2026-11-30-baseline/diagnostics.json` 无 pageerror / console error
- [x] `docs/design/UI_AUDIT.md` 完成（P0/P1/P2 + 分页面观察 + 保留项）

## C1 设计权威

- [x] `docs/design/` 9 份规范文档齐全
- [x] 文档内容与 spec §6-§10 一致，且每份有禁止项

## C2 Tokens 与构建

- [x] `packages/design-tokens/tokens.css` 为唯一源；两端生成文件一致
- [x] `python3 scripts/sync_design_tokens.py --check` 通过
- [x] `cd web && npm run typecheck && npm run build` 通过
- [x] `cd desktop && npm run typecheck && npm run build` 通过

## C3 Web 共享原语

- [x] 原语组件与 `ui.css` 落地，工作台已迁移
- [x] 原语只使用 `--ipx-*` token

## C4 Web 外壳

- [x] 4 组导航、21 入口全部可达
- [x] 390px 侧栏为抽屉，可开关；无横向破版（`quality.json` 溢出=0）
- [x] 页面头部单一 H1，无重复标题
- [x] 无渐变主按钮、无 Logo 渐变容器、静态面板无阴影

## C5 Desktop 外壳

- [x] 品牌 mark 与主按钮无渐变
- [x] 命令面板 ⌘K 全键盘可用，覆盖跳转/新建对话/刷新/切换模式/折叠
- [x] 折叠侧栏与 Inspector 正常；Inspector 按视图裁剪
- [x] Tauri dev 窗口登录与主要视图可用（已验证登录、任务中心、代码工作台文件树/编辑器/终端、Git 变更列表与 Diff、未跟踪文件丢弃确认；暂存、提交、分支切换、重命名、删除均在临时 Git 仓库完整验证，真实仓库索引未被改动；文件已保存时「保存」按钮正确禁用）

## C6 Web 核心页面

- [x] 工作台、AI 对话、数字员工、Agent 团队、知识库完成视觉统一
- [x] 1440/1024/390 截图无破版
- [x] 空/加载/错误态有明确下一步动作

## C7 Web 管理区

- [x] AdminWorkspace 与 12 个管理页统一页头/Tab/表格/表单/空态
- [x] 键盘可达，筛选与操作不丢失
- [x] 页面截图通过视觉清单

## C8 Desktop 工作区视图

- [x] dashboard/chat/tasks/detail/inbox/agents/knowledge 统一
- [x] 空/加载/错误态统一
- [x] 截图与 build 通过

## C9 Desktop 专业视图

- [x] 10 个专业视图统一
- [x] 代码工作台工具栏/面板/空态统一（浏览器预览；原生能力待手动复核）
- [x] 1024 宽窗口不破版（溢出=0）

## C10 最终验收

- [x] 全量截图重跑，console/pageerror = 0
- [x] 视觉清单（spec §12.2）逐项通过
- [x] 无渐变背景/按钮/Logo 容器、无 Glow、无静态阴影、无卡片嵌套
- [x] 无装饰性标题图标、无 eyebrow、无无意义统计
- [x] 键盘 Tab/焦点/命令面板/Dialog 焦点锁定通过
- [x] 未改变 API、路由 hash、状态管理与数据字段；演示模式可用
- [x] `docs/progress.md` 已更新；测试账户与临时文件已清理
      （审查账号仅存于本地开发库、无删除 API，保留用于复现截图；`/tmp` 产物已清理）
