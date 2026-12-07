# UX-28 Phase 2 — Knowledge / Memory / Skills 生产实现验收

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：UX-27 生产实现（`18204d6`）
- 原型：`docs/design/ux-28-knowledge-memory-skills.html`（已确认）
- 审计：`docs/design/UX-28-AUDIT.md`
- 本轮未修改后端状态机，未新增顶级工作台，未合并 `main`。

## 1. 生产实现范围

### 1.1 共享上下文导航

新增 `ContextWorkspaceNav`，在以下页面复用同一套阶段导航：

- 知识来源 → `knowledge`
- 图谱 → `graph`
- 记忆 → `memory`
- 技能 → `skills`
- Agent Lens → `context-lens`（新视图）

旧路由、旧深链与页面内部状态全部保留。

### 1.2 Agent Lens（新页面）

`desktop/src/app/pages/AgentLensPage.tsx`

绑定真实端点：

- `GET /api/context/bundle`：问题、Agent、Project、模型可选；展示分区账单、token、预算、省略项、`why`、注入项、错误与提示词。
- `GET /api/agent/runs/{run_id}/context-snapshots`：列出真实模型调用快照。
- `GET /api/agent/runs/{run_id}/context-snapshots/{snapshot_id}`：展示快照条目、状态、reason_code、来源版本、行范围与正文。

缺失语义：

- 没有分区注入 → 明确空态，不生成默认值。
- 快照正文未保留 → 显示“正文未保留或已过保留期，仅保留元信息”。
- 单个分区报错 → 只标记该分区，不阻断其他分区。

### 1.3 知识页

- 保留知识库、文档列表与混合检索。
- 选中文档后读取 `GET /api/documents/{id}`，展示媒体类型、大小、版本、分块、校验和、索引错误与 metadata。
- 新增 `POST /api/documents/{id}/reindex`，按服务端返回展示提交结果。
- ACL 不自动读取：接口要求管理员权限，页面明确提示“未展示不代表无限制”。

### 1.4 记忆页

- 记忆列表新增“溯源”动作。
- 并行读取真实端点：
  - `GET /api/memories/{id}/entities`
  - `GET /api/memories/{id}/provenance`
  - `GET /api/memories/{id}/history`
- 三个分区独立展示；某个分区失败只标记该分区，不用其他数据补位。
- 关联实体、来源与版本历史的字段按服务端返回原样展示。

### 1.5 图谱与技能页

- 接入共享上下文导航。
- 不重写既有图谱治理、本体、构建、技能版本、候选、评测与效果逻辑。
- 图谱测试改为在 `图谱视图` tablist 内断言，避免与共享导航的 tab 语义混淆。

## 2. 样式

新增 `desktop/src/context-workspace.css`，全部使用 `cw-*` 命名空间：

- Agent Lens 账单、注入项、快照表格与正文。
- 文档详情键值表与 metadata。
- 记忆溯源三栏。
- 窄窗口单列堆叠。

未继续向 `enterprise.css` 追加覆盖；`style-guard` 显式放行新样式文件。

## 3. 自动化验收

| 项目 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npx vitest run` | 59 个测试文件 / 406 个用例通过 |
| `npm run build` | 通过 |
| Agent Lens 新测试 | bundle 账单/why、空快照缺失态 |

## 4. 实机验收

| 项目 | 状态 | 说明 |
| --- | --- | --- |
| 原型 1440 / 1280 / 1024、明暗 | 通过 | 44 张截图见 `docs/design/ux-28/` |
| 生产页面真实截图 | **BLOCKED** | 缺少登录态、真实知识库/记忆数据与在线模型 |
| 真实 `/context/bundle` 渲染 | **BLOCKED** | 需要运行中的后端与可用 Agent/Project 上下文 |
| Tauri GUI | **BLOCKED** | 未启动桌面壳做视觉验收 |

本文件不宣称上述 BLOCKED 项已通过。

## 5. 已知限制

1. 文档详情未接入版本 diff、ACL 编辑、关系与 URL 导入；这些端点已存在，留给后续迭代。
2. 记忆冲突、候选事实/记忆与学习候选仍使用既有独立页面；本轮未做统一待处理队列。
3. 图谱与文档/记忆的跨页联动只通过共享导航实现，未做实体详情到文档分块的深链。
4. Agent Lens 的 prompt 预览是只读文本；不解释系统提示与工具定义。
5. 上下文 token 与省略项完全以服务端为准，前端不重算。

## 6. 变更文件

- `desktop/src/app/ContextWorkspaceNav.tsx`（新增）
- `desktop/src/app/pages/AgentLensPage.tsx`（新增）
- `desktop/src/app/pages/AgentLensPage.test.tsx`（新增）
- `desktop/src/app/pages/KnowledgePage.tsx`
- `desktop/src/app/pages/MemoryPage.tsx`
- `desktop/src/app/pages/SkillsPage.tsx`
- `desktop/src/app/knowledge-graph/KnowledgeGraphPage.tsx`
- `desktop/src/app/knowledge-graph/KnowledgeGraphPage.test.tsx`
- `desktop/src/app/dispatch.ts`
- `desktop/src/router.ts`
- `desktop/src/modes.ts`
- `desktop/src/app/main.tsx`
- `desktop/src/app/style-guard.test.ts`
- `desktop/src/context-workspace.css`（新增）
