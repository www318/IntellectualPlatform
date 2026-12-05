# UI-20 — Change Review 可视化审查与人工反馈

> 基线：`main` @ `8009e5b`（UI-19 Agent 对话体验）。
> 本文记录变更审查工作台的现状审计、真实数据契约、本轮修复、验收证据与受限项。
> 浏览器截图使用固定夹具，仅用于视觉验收，不代表真实运行数据。

## 1. 编号与范围

`docs/design/UI-16-AUDIT.md` 原计划把 Change Review 顺延到后续阶段；按当前路线图，
本轮以 **UI-20** 表示「Change Review 可视化审查与人工反馈」，后续阶段顺延为
UI-21 跨工作台联动、UI-22 产品级视觉验收。

审计覆盖 9 个入口：

| 页面 | 路由 | 现有组件 |
| --- | --- | --- |
| 变更审查列表 | `change-reviews` | `ChangeReviewsPage` |
| 审查仪表盘 | `change-review-dashboard` | `ChangeReviewDashboardPage` |
| 审查会话 | `change-review-session` | `ChangeReviewSessionPage` + `ChangeReviewDiffPanel` |
| 决策列表 | `change-review-decisions` | `ChangeReviewDecisionsPage` |
| 决策详情 | `change-review-decision` | `ChangeReviewDecisionPage` |
| 冲突工作台 | `change-review-conflicts` | `ChangeReviewConflictsPage` |
| 人工审核 | `change-review-human-review` | `ChangeReviewHumanReviewPage` |
| 执行轨迹 | `change-review-trace` | `ChangeReviewTracePage` + 共享 `TraceFeed` |
| 审查报告 | `change-review-report` | `ChangeReviewReportPage` |

本轮不修改后端、不伪造数据、不做大重构。所有写操作仍对应已实现端点，并保留服务端
幂等 / 版本校验语义。

## 2. 审计方法

1. 只读盘查页面、`hooks/useChangeReviews.ts`、`change-reviews-api.ts`、
   `change-review-events.tsx` 与共享 UI（`TraceFeed`、`Tabs`、`Select`、`Button`），
   逐个核对真实端点与类型契约。
2. 用 Playwright Core + 本机 Chrome，对 9 个页面在 **1440 / 1280 / 1024** 三档宽度、
   **明 / 暗** 两套主题下渲染固定夹具，采集：
   - 横向溢出（面板与 document）；
   - 控制台 error / pageerror；
   - 选中行（`aria-pressed` / `.is-active`）、Diff 行、Trace 行、泳道数量。
3. 对每个可复现问题先写回归用例，再修实现；最后运行 typecheck、全量单测与构建。

## 3. 真实数据契约

| 数据 | 端点（全部为已实现接口） | 使用位置 |
| --- | --- | --- |
| 会话列表 / 详情 | `GET /api/change-reviews/sessions[/{sid}]` | 列表、会话、跨页导航 |
| 汇总 | `GET /api/change-reviews/digest` | 仪表盘 |
| Reviewer 执行 | `GET .../sessions/{sid}/agents` | 会话、轨迹、报告 |
| Finding | `GET .../sessions/{sid}/findings` | 会话、轨迹、报告 |
| 冲突组 / 详情 | `GET .../sessions/{sid}/conflicts[/{cid}]` | 会话、冲突、报告 |
| 成本 | `GET .../sessions/{sid}/costs` | 会话、报告 |
| 决策运行 / 决策 | `GET .../decision-runs`、`.../decision-runs/{rid}/decisions`、`.../decisions/{did}` | 决策列表 / 详情 |
| Diff | `GET .../sessions/{sid}/diff` | 会话 Diff 面板 |
| 人工审核队列 / 详情 / 历史 | `GET .../human-reviews`、`.../human-reviews/{aid}`、`.../{aid}/history` | 人工审核 |
| 事件流 | `GET .../sessions/{sid}/events`（SSE，`after` 断点续传） | 会话、轨迹 |
| 报告 | `GET .../sessions/{sid}/review-report` | 报告 |

写操作契约未变：启动会话、创建 / 执行 Analysis Batch、运行冲突裁决、创建 / 提交 /
撤回人工审核、提交冲突仲裁。人工审核提交与撤回都携带 `expectedVersion` 与
`Idempotency-Key`；批次创建以输入指纹幂等，重复点击复用同一批次。

## 4. 审计发现与修复

### 4.1 参数切换时展示上一个会话 / 任务的数据（已修复）

`hooks/useChangeReviews.ts` 原先在依赖键变化后只把 `loading` 置真，`data` 仍保留
上一组参数的结果；页面又优先渲染已有数据。实际后果：

- 在人工审核队列点选另一个任务时，右侧仍显示上一个任务的 Finding、版本与
  `canSubmit`，用户可能用旧版本号对新任务提交裁决；
- 冲突工作台切换冲突组、决策页切换 Run、会话页切换 Session 时，也会短暂展示
  错配数据。

修复：`useAsync` 改为 **按参数键存储快照**。键不一致时立即返回 `data = null`、
`loading = enabled`，旧请求的响应通过请求序号丢弃；同一键内重载失败仍保留上一次
成功数据并显示错误（避免刷新失败时整页空白）。

回归用例：`desktop/src/app/hooks/useChangeReviews.test.tsx`。

### 4.2 跨页证据定位会锁死 Diff 文件下拉（已修复）

从决策 / Finding 跳转到会话并携带文件路径后，`ChangeReviewDiffPanel` 的 effect 在
每次 `path` 变化时都会把选择强制拉回证据文件，用户无法查看其他文件。

修复：记录已应用的 `focusPath`，定位只应用一次；证据文件不在 Diff 中时回退首个
文件并保留现有提示。

回归用例：`ChangeReviewWorkbenches.test.tsx`「跨页证据定位只应用一次」。

### 4.3 人工反馈的幂等键与表单跨任务残留（已修复）

- 切换审核任务后，原实现继续复用同一个 `Idempotency-Key`；若上一个任务提交失败，
  新任务的重试可能被服务端当作同一操作重放。现在切换任务即生成新键，同一任务内
  的重试仍复用同一个键。
- 切换任务时不再携带上一个任务的理由与裁决，避免把错误理由提交给新任务。

回归用例：「切换审核任务后使用新的幂等键」同时断言新任务理由为空。

### 4.4 撤回后仍展示过期的「已提交」结果（已修复）

撤回成功后，旧的提交结果卡片仍显示「已提交 · 任务状态 APPROVED」，与当前
`WITHDRAWN` 冲突。现在撤回成功会清空旧提交结果，只保留撤回回执。

回归用例：「撤回成功后不再展示已过期的提交结果」。

### 4.5 列表选中没有反馈，且缺少可访问状态（已修复）

人工审核队列与冲突列表的选中项原先没有任何视觉差异，键盘 / 读屏也不知道当前项。
现在两处选中行都带 `.is-active`（品牌底色 + 左侧色条）与 `aria-pressed`。

回归用例：冲突列表断言 `aria-pressed` 从 `false` 变 `true` 且类名包含 `is-active`。

### 4.6 状态与裁决结果直接显示英文枚举（已修复）

截图复核发现冲突列表显示 `OPEN · 未知`、审核队列显示 `PENDING`、Reviewer 显示
`succeeded`、未启动会话显示 `prepared`。新增集中文案映射：

| 域 | 示例映射 |
| --- | --- |
| 冲突状态 | `open → 未终结`、`resolved → 已终结`、`escalated → 已升级` |
| 裁决结果 | `duplicate_merged → 重复已合并`、`severity_adopted → 采用较高严重度`、`evidence_arbitrated → 按证据裁决`、`needs_human → 需人工裁决`、空值 → `未裁决` |
| 裁决运行状态 | `RESOLVED → 已裁决`、`NEEDS_HUMAN → 需人工` |
| 审核任务状态 | `PENDING → 待处理`、`APPROVED → 已接受`、`WITHDRAWN → 已撤回` 等 |
| 共享状态 | `prepared → 已准备`、`partially_completed → 部分完成`、`succeeded → 已成功` |

未知值一律原样返回，不伪装成已知状态。该映射用于会话、决策、冲突、人工审核与
报告（含 Markdown 导出）。

回归用例：`change-reviews.test.ts`「冲突与人工审核文案」。

### 4.7 长事件流无上限渲染（已修复）

UI-16 Phase 4 的目标是单视图最多渲染 200 条事件，但执行轨迹页此前把全部事件直接
传给 `TraceFeed`。现在只渲染最近 200 条，并如实说明折叠数量；会话页只展示最近
20 条时也增加了说明，指引完整事件到执行轨迹页。

回归用例：执行轨迹注入 201 条事件，断言只渲染 200 行并出现折叠说明；会话页注入
21 条事件，断言出现「仅显示最近 20 条」说明。

### 4.8 决策页输入框与路由不同步、加载时显示 0（已修复）

同一页面内路由切换到另一个会话时，Session 输入框仍显示上一个 ID；加载期间 KPI
显示 `0`，容易被理解为真实统计。现在路由变化同步输入框，未拿到数据时 KPI 显示
`—`。

回归用例：`ChangeReviewDecisionsPage.test.tsx`「路由切换到另一个会话时同步输入框」。

### 4.9 共享按钮的禁用态与主按钮文字（已修复）

会话处于「已完成」时，「启动审查」虽然不可点，但与可用按钮视觉一致；暗色主题下
主按钮文字使用 `--ipx-surface`，对比度不符合品牌按钮语义。现在：

- `.btn:disabled` 统一半透明 + `not-allowed`，主按钮禁用时不再有 hover 变亮；
- 主按钮文字改用已有的 `--ipx-on-brand`（两套主题均为白色）。

## 5. 空 / 错 / 加载 / 断线状态

| 场景 | 行为 |
| --- | --- |
| 会话 / 冲突 / 决策 / 报告加载 | 骨架 / `LoadingState`，不在新参数下渲染旧数据 |
| 接口失败 | `ErrorState` + 重试；同一参数重载失败保留旧数据但显示错误 |
| 404（跨租户） | 明确提示可能已删除或属于其他租户 |
| 无事件且连接已关闭 | 「没有可回放的事件」 |
| 事件流中断 | 错误提示 + 「重新连接」，按 `sequence` 续传 |
| 无 Reviewer / 无 Finding / 无冲突 / 无待审任务 / 无决策 | 各自空状态给出下一步说明 |
| 人工提交 409 | 展示版本冲突、保留已填理由，可重新读取后再次提交 |
| 撤回 / 提交结果 | 成功回执与当前任务状态一致；撤回后不再显示过期提交结果 |

## 6. 键盘与可访问性

- 工作台导航与仪表盘入口使用 `tablist` / `role="tab"`，支持左右方向键与
  `aria-selected`。
- 人工审核队列与冲突组是原生 `button`，现在暴露 `aria-pressed` 并带可见选中态。
- 事件流连接状态使用 `role="status"` + `aria-live="polite"`。
- 错误使用 `role="alert"`；重复操作通过 `aria-busy` 与禁用态表达。
- Diff 文件选择、裁决选择、理由输入都有显式标签。

## 7. 性能与长列表

- 执行轨迹只渲染最近 200 条事件；会话页只渲染最近 20 条并说明。
- Diff 只渲染当前文件的逐行内容，长行在面板内横向滚动。
- Finding / 决策列表仍为一次性渲染，未引入虚拟滚动（当前数据规模可控，避免新增
  依赖）。
- SSE 已由 `change-review-events` 去重、按 `sequence` 断点续传并收敛终态。

## 8. 验收证据

在 `desktop/` 下执行：

```bash
npm run typecheck   # 通过
npm test -- --run   # 56 个文件 / 393 个用例全部通过（基线 55 / 382）
npm run build       # 通过
```

浏览器验收：9 个页面 × 1440 / 1280 / 1024 × 明 / 暗。结果：

- 控制台 error / pageerror：**0**；
- 面板与 document 横向溢出：**0**；
- 选中行、Diff 行、Trace 行、泳道数量与夹具一致；
- 截图目录：`.screenshots/ui20-change-review/`（本地验收产物，不入库）。

## 9. 未改动 / 受限项

- **不改后端**：状态机、幂等键、版本校验、租户隔离仍由服务端负责；前端只做展示
  与请求编排。
- **批次执行**：刷新页面后内存中的「当前批次」丢失，需要再次点击「创建 Analysis
  Batch」以复用同一输入指纹，然后才能执行；这是现有端点设计，本轮未新增「从 Run
  列表直接执行」的新接口调用。
- **队列上限**：人工审核队列一次最多 100 条，页面未做分页；更大的队列需要服务端
  提供 total / 游标后再补 UI。
- **事件上限**：超过 200 条时仅折叠展示，不丢弃数据；完整序号仍可通过事件流接口
  按 `after` 继续消费。
- **冲突成员缺失 Finding**：若成员 Finding 不属于当前会话，页面保留「不可见」与
  「没有关联决策 / 证据」的诚实占位，不推测内容。
- **虚拟滚动**：未引入；如后续单会话 Finding 数量显著增长，再评估分页或虚拟化。

## 10. 本轮涉及文件

- `desktop/src/app/hooks/useChangeReviews.ts`
- `desktop/src/app/hooks/useChangeReviews.test.tsx`
- `desktop/src/app/ChangeReviewDiffPanel.tsx`
- `desktop/src/app/ChangeReviewHumanReviewPage.tsx`
- `desktop/src/app/ChangeReviewConflictsPage.tsx`
- `desktop/src/app/ChangeReviewDecisionsPage.tsx`
- `desktop/src/app/ChangeReviewDecisionPage.tsx`
- `desktop/src/app/ChangeReviewSessionPage.tsx`
- `desktop/src/app/ChangeReviewTracePage.tsx`
- `desktop/src/app/ChangeReviewReportPage.tsx`
- `desktop/src/app/change-reviews-api.ts`
- `desktop/src/app/change-reviews.test.ts`
- `desktop/src/app/ChangeReviewWorkbenches.test.tsx`
- `desktop/src/app/ChangeReviewSessionPage.test.tsx`
- `desktop/src/app/ChangeReviewDecisionsPage.test.tsx`
- `desktop/src/ui.ts`
- `desktop/src/enterprise.css`
- `desktop/src/style.css`
