# UI-21 — 跨工作台联动

> 基线：`main` @ `c59c058`（UI-20 Change Review 可视化审查）。
> 本文记录跨工作台联动的路由契约审计、本轮修复、验收证据与受限项。
> 浏览器验收使用固定夹具，仅用于联动与视觉验证，不代表真实运行数据。

## 1. 编号与范围

`docs/design/UI-16-AUDIT.md` 的路线图中，UI-20 为 Change Review，UI-21 为
**跨工作台联动**，UI-22 为产品级视觉验收。

本轮只审计「页面之间如何互相到达、参数如何跨页传递」。不新增业务功能、不改后端、
不伪造数据、不做路由大重构。

覆盖的联动面：

| 维度 | 检查点 |
| --- | --- |
| 地址与 hash | `#/app/<slug>[/<id>]` 的解析/序列化、旧地址兼容、未知地址 |
| 深链 | 带 id 的详情页直接打开后是否渲染目标对象 |
| 跨页 ID | `runId`、`sessionId`、`decisionId`、`conflictId`、`filePath` 的编码与还原 |
| 工作台跳转 | Agent 看板 / 指挥中心 / Timeline / 变更审查各页之间的入口 |
| 标签与地址同步 | 主标签高亮、`ensureTab`、`lastIds` 恢复 |
| 状态表现 | 缺少参数、对象不存在、加载与错误态 |
| 键盘与可访问性 | 工作台 `Tabs` 的方向键、`aria-selected` |
| 竞态 | 路由参数切换时数据是否错配（UI-20 已按参数键快照隔离） |

## 2. 路由契约

路由只有「视图 + 单 id」的能力，复合键由页面自行编码：

- `desktop/src/router.ts`
  - `parseRoute(hash)` / `routeHash(view, id)` 是桌面端与经典界面的共同契约；
  - `ID_VIEWS` 决定哪些视图允许/序列化第二段 id；
  - `routeHash` 对 id 做 `encodeURIComponent`，`parseRoute` 解码还原；
  - 复合键（如 `sessionId:runId`、`sessionId:filePath`）整体作为一个 id，
    由页面用 `encodeCompositeId` / `decodeCompositeId` 拆分，段数不符时拒绝。
- `desktop/src/app/router.ts`
  - `useRoute` 把 hash 变成可订阅状态；未知地址不再静默回落工作空间；
  - `navigate` 写 hash，`goBack` 优先使用应用内历史，否则回到兜底视图。
- `desktop/src/app/dispatch.ts` 按视图分派页面；凡是 dispatch 接收 `id` 的视图，
  都必须在 `ID_VIEWS` 中登记，否则 id 会被静默丢弃。

## 3. 审计发现与修复

### 3.1 Agent Timeline 的运行 id 在地址中被丢弃（已修复）

`dispatch.ts` 以 `AgentTimelinePage({ runId })` 渲染执行时间线，页面内点击左侧
运行列表、Agent 看板卡片、指挥中心的「轨迹」都通过
`navigate("agent-timeline", runId)` 进入；但 `desktop/src/router.ts` 的 `ID_VIEWS`
**漏登记了 `agent-timeline`**。实际后果：

- 在 `#/app/agent-timeline` 点击任意运行：`routeHash` 丢掉 id，得到与当前相同的
  hash，`navigate` 命中「地址未变化」提前返回，**点击没有任何反应**，右侧永远停在
  「选择一条运行」；
- 从 Agent 看板或指挥中心打开某个运行：只能落到空白时间线，目标运行丢失；
- 深链 `#/app/agent-timeline/<runId>` 解析出的 id 为 `null`，无法直接打开目标运行。

这与 `desktop/src/router.test.ts` 顶部记录的历史缺陷同类：早期「除 tasks 外所有
视图的 id 都被丢弃」曾导致 Change Review 各页始终显示「缺少 Session ID」，当时
补齐了 Change Review，但漏掉了 Agent Timeline。

修复：在 `ID_VIEWS` 中登记 `agent-timeline`。

回归用例（两层都覆盖）：

- `desktop/src/router.test.ts`：`parseRoute` / `routeHash` 对
  `#/app/agent-timeline/run-1` 双向保留 id。
- `desktop/src/app/router.test.ts`：
  - `resolveRoute("#/app/agent-timeline/run-1")` 返回 `run-1`；
  - 一张「所有带 id 视图」的往返表，逐个断言
    `resolveRoute(routeHash(view, id))` 还原 `{ view, id }`，避免后续再漏登记；
  - `navigate("agent-timeline", "run-1")` 确实把 id 写进地址。

### 3.2 已核对、无需改动的联动

以下跨页 ID 链路本轮逐一核对，编码/解码与页面参数语义一致：

| 来源 → 目标 | 携带 id | 目标页处理 |
| --- | --- | --- |
| 会话页 → 决策列表 | `session:run` | `decodeCompositeId(.., 2)` 取会话与 Run |
| 会话页 → 冲突工作台 | `session:conflict` | 复合路由自动选中冲突组 |
| 会话页 → 决策详情 | `session:decision` | 取会话与决策 |
| 决策详情 → 决策列表 | `session:run` | 取会话与 Run |
| 决策 / 冲突 / 报告 → 决策详情 | `session:decision` | 取会话与决策 |
| 决策详情 → 会话 Diff | `session:filePath` | Diff 面板定位一次，可再手动切换 |
| 执行轨迹 → 决策列表 | `session:run` | 取会话与 Run |
| 人工审核 → 关联决策 | `session:decision` | 取会话与决策 |
| 看板 / 指挥中心 / Timeline → Timeline | `runId` | 本轮修复后保留 |
| 任务列表 / 活动 / 收件箱 / 团队 → 任务详情 | `runId` | 任务详情页读取 |
| 插件市场 → 插件详情 | `pluginId` | 插件详情页读取 |

## 4. 已记录但本轮未改

这些是审计中确认存在的联动体验问题，但修复会改变既有命名/路由契约或需要后端配合，
本轮按「不伪造、不扩大改动面」原则保留：

- **任务列表路由的标签文案**：`#/app/tasks` 按契约解析为视图 `task-detail`（无 id
  时由 dispatch 渲染任务列表），因此主标签显示「任务详情」，而页面标题是「任务中心」。
  这是视图命名与标签取值的既有约定，改文案会影响布局 Schema 中的标签语义，本轮只记录。
- **对话引用跳知识库**：ChatPanel 的引用按钮调用
  `navigate("knowledge", citation.document_id)`，`knowledge` 不在 `ID_VIEWS`，
  且 `KnowledgePage` 不接收文档 id。结果会打开知识库工作台但无法定位到被引用文档；
  跨知识库定位需要后端提供文档→知识库的查询契约，本轮不新增接口。
- **重启后恢复的详情标签**：布局只持久化视图名，不持久化业务 id（`lastIds` 仅存在于
  当前会话）。因此重启后点击恢复出来的详情标签，会进入该页「缺少参数」的诚实空态，
  而不是伪造一个 id。

## 5. 状态与可访问性

- 未知地址显示「页面不存在」，不再静默落到工作空间。
- 详情页缺少 id 时给出明确的「请从…进入」空态，不请求后端。
- 对象不存在（如 404/跨租户）由各页的错误态如实说明，不推测内容。
- 工作台导航使用 `role="tablist"` / `role="tab"`、`aria-selected`、roving tabIndex，
  支持左右方向键与 Home/End。
- 主标签栏的每个标签是原生 `button`，点击走 `openTab`，地址是唯一真相。

## 6. 验收证据

在 `desktop/` 下执行：

```bash
npm run typecheck   # 通过
npm test -- --run   # 56 个文件 / 397 个用例全部通过（基线 56 / 393）
npm run build       # 通过
```

修复前，新增回归用例的实际失败输出：

- `resolveRoute("#/app/agent-timeline/run-1")` 得到 `id: null`；
- 往返表在 `agent-timeline` 一项失败；
- `navigate("agent-timeline", "run-1")` 后地址仍是 `#/app/agent-timeline`。

浏览器验收（Playwright Core + 本机 Chrome，固定夹具，2 套主题 × 3 档宽度）：

- 深链 `#/app/agent-timeline/run-1`：地址保留 `/run-1`，右侧渲染目标运行，
  左侧 1 个选中项；
- 在无 id 的时间线点击运行：地址变为 `#/app/agent-timeline/run-1`，详情渲染；
- 1440 / 1280 / 1024 三档宽度均无横向溢出；
- 控制台 error / pageerror：**0**；
- 截图目录：`.screenshots/ui21-cross-workbench/`（本地验收产物，不入库）。

## 7. 本轮涉及文件

- `desktop/src/router.ts`（`ID_VIEWS` 登记 `agent-timeline`）
- `desktop/src/router.test.ts`（路由契约回归）
- `desktop/src/app/router.test.ts`（带 id 视图往返表与 `navigate` 回归）
- `docs/design/UI-21-CROSS-WORKBENCH.md`（本文）
