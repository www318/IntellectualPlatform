# UX-27 Phase 0 — Change Review & Controlled Delivery 只读审计

- 分支：`codex/e2e-04b-desktop-orchestration`
- 审计基线：`a412d17`（UX-26 生产实现）
- 审计方式：只读源码与路由，不修改生产代码、不启动写操作。
- 结论先行：**审查引擎与受控交付后端已经完整存在；桌面端只有“审查”，没有“交付”**。UX-27 的主要工作是补上以 Session 为中心的工作台与 Delivery UI，而不是重写业务。

## 1. 现有桌面端页面

| 页面 | 文件 | 路由 / ViewName | 真实数据 | 现状问题 |
| --- | --- | --- | --- | --- |
| 会话列表 | `ChangeReviewsPage.tsx`（134 行） | `change-reviews` | `GET /change-reviews/sessions` | 固定最近 30 条，无服务端筛选/分页；纯列表 |
| 新建审查 | `ChangeReviewNewPage.tsx`（444 行） | `change-review-new` | Digest → Session → Start | 只读取**当前工作区**未提交变更，不支持多 Worktree 汇总 |
| 会话详情 | `ChangeReviewSessionPage.tsx`（446 行） | `change-review-session/:sid` | Session / Agents / Findings / Conflicts / Costs / Decision Runs / SSE | 卡片式 KPI + 多段 panel，审查过程被切成统计块 |
| Diff | `ChangeReviewDiffPanel.tsx`（104 行） | 会话页内嵌 | `GET .../diff`（冻结 digest） | 仅 Unified、仅文件下拉框；无行号列、无 Split、无 Finding 锚点 |
| 决策列表 | `ChangeReviewDecisionsPage.tsx`（253 行） | `change-review-decisions/:sid:rid` | Decision Runs / Decisions | 需显式选 Run，独立页面 |
| 决策详情 | `ChangeReviewDecisionPage.tsx`（404 行） | `change-review-decision/:sid:did` | Finding / Evidence / Reviewer / Conflict / Human / Validation | 六段纵向长文；验证历史在源决策上，需额外跳转 |
| 冲突工作台 | `ChangeReviewConflictsPage.tsx`（494 行） | `change-review-conflicts/:sid` | 冲突组 / 详情 / 裁决历史 | 与决策、人工审核割裂，语义需用户自己拼接 |
| 人工审核 | `ChangeReviewHumanReviewPage.tsx`（594 行） | `change-review-human-review/:sid` | 队列 / 详情 / 历史 / 审计 | ACCEPT 不等于 VALIDATED，但页面层级上容易被误读 |
| 执行轨迹 | `ChangeReviewTracePage.tsx`（307 行） | `change-review-trace/:sid` | Agents / SSE / 决策 Run | 与 Review 画布、Session 主视图分离 |
| 审查报告 | `ChangeReviewReportPage.tsx`（543 行） | `change-review-report/:sid` | `review-report` | 只读长报告，适合归档，不适合日常操作 |
| 概览 | `ChangeReviewDashboardPage.tsx`（133 行） | `change-review-dashboard` | `GET /change-reviews/digest` | 聚合正确，但仍是卡片 KPI，不是工作入口 |
| 工作台导航 | `ChangeReviewWorkbenchNav.tsx`（107 行） | 会话级/入口级 Tabs | — | 六个横向 Tab：会话 / 决策 / 冲突 / 人工审核 / 执行轨迹 / 审查报告 |

数据层：

- `desktop/src/app/hooks/useChangeReviews.ts`（276 行）：`useState + useEffect + requestId` 轻量 Hook，失败保留上次数据。
- `desktop/src/app/change-reviews-api.ts`（670 行）：会话、Agent、Finding、Conflict、Human Review、Diff、Decision、Validation、Report、SSE、Digest、Analysis Batch 均已有绑定。
- `desktop/src/app/change-review-events.tsx`：SSE 按 `sequence` 断点续传与去重。

**已确认不存在的东西**：

- 桌面端没有任何 `delivery-gate` / `delivery-apply` / `delivery-commit` / `delivery-merge` / `delivery-recovery` / `delivery-audit` 的 API 绑定。
- 没有 Delivery / Approval / Recovery / Audit 页面，也没有对应 ViewName。
- 没有 Monaco Diff 挂载；现有 Diff 是原生文本行。`src/editor.ts` 是全局单例，跨页挂载会 `disposeEditors()`，不能直接复用。

## 2. 后端真实能力

### 2.1 审查链路（`change_review_sessions.py` / `change_reviews.py`，58 个端点）

已核实存在并按会话隔离：

- Digest：创建 / 列表 / 详情 / 删除 / 覆盖度 / 事件。
- Session：创建（支持 `deferExecution`）/ 列表 / 详情 / 启动。
- Agents / Findings / Finding 版本 / Finding feedback。
- Analysis Batch：`POST .../decision-runs`（冻结输入，幂等复用）；`POST .../execute`。
- Decision：Decision Runs / Decisions / 详情 / 同 Finding 决策链。
- Validation：按 Decision 或按 Run 触发；验证历史读取。
- Conflict：冲突组 / 详情 / 确定性裁决 / 追踪 / 人工裁决（`KEEP_MEMBER`、`KEEP_ALL`、`REJECT_ALL`、`ESCALATE`、`REOPEN`）。
- Human Review：队列 / 创建任务 / 提交裁决（`ACCEPT`、`REJECT`、`REQUEST_REVISION`）/ 撤回 / 历史 / 审计。
- 其它：Report、Review Report、Costs、Digest 汇总、Diff、SSE、冲突解决人工审核。

### 2.2 受控交付链路（14 个端点）

| 阶段 | 端点 | 关键语义 |
| --- | --- | --- |
| Gate | `GET .../delivery-gate` | 确定性阻断项、`fingerprint`、`allowedActions`、当前授权 |
| Authorization | `GET/POST .../delivery-gate/authorizations` | `APPROVE / WAIVE / REJECT`，带 `expectedFingerprint`；追加式历史 |
| Apply Plan | `POST .../delivery-apply/plan` | 只读探测 + 模拟 hunk 匹配；返回 `planHash`，不写文件 |
| Apply | `POST .../delivery-apply` | 校验授权 → 重评门禁 → 比对 planHash → 设备逐文件写入；失败 409 带最新记录 |
| Commit | `POST .../delivery-commit` | 仅基于成功的 Apply；设备端过 `files_scope` + `expected_head`；**不 push** |
| Local CI | `POST .../delivery-ci` | 逐文件比对 HEAD 内容 SHA-256，追加式记录；merge 必须引用 `verified` |
| Merge | `POST .../delivery-merge` | 需 commit + verified CI；目标分支显式传入；冲突设备端 abort；**不 push** |
| History | `GET .../delivery-commits` | Commit / CI / Merge 追加式历史 |
| Audit | `GET .../delivery-audit` | 时间线 + 一致性校验 + 可恢复动作 |
| Recovery Plan | `GET .../delivery-recovery-plan` | 只读建议 |
| Recovery | `POST .../delivery-recover` | `ROLLBACK_APPLY / RESTORE_FILE / RETRY_CI` |
| Cleanup | `POST .../delivery-cleanup` | 移除 Worktree 目录、尝试安全删分支；未合并时保留并记 `partial` |

门禁阻断项（`delivery/gate.py`）：

| code | 可豁免 | 含义 |
| --- | --- | --- |
| `SESSION_NOT_FINISHED` | 否 | 审查未结束 |
| `NO_DECISIONS` | 否 | 有 Finding 但无 Decision |
| `HUMAN_REVIEW_OPEN` | 否 | 人工审核未完成 |
| `VALIDATION_MISSING` | 否 | 已确认 Finding 未验证 |
| `VALIDATION_FAILED` | 否 | 验证运行失败 |
| `VALIDATION_NEEDS_HUMAN` | 否 | 验证挂起 |
| `AGENTS_FAILED` | 是 | 部分 Reviewer 失败 |
| `NEEDS_HUMAN_DECISIONS` | 是 | 存在 NEEDS_HUMAN 决策 |
| `CONFLICTS_OPEN` | 是 | 冲突未终结 |
| `CONFLICTS_NEEDS_HUMAN` | 是 | 冲突等人工 |
| `BLOCKING_FINDINGS` | 是 | 已验证的高严重度问题 |

### 2.3 不能在前端伪装的状态

1. `PROPOSED` 与 `VALIDATED` 是**追加式两条记录**，不是同一行状态翻转；VALIDATED 的验证历史挂在源 Decision 上。
2. 人工 `ACCEPT` 只是审核结论，**不等于** `VALIDATED`，也不等于交付放行。
3. 门禁 `fingerprint` 随任何审查状态变化；授权记录绑定当时 fingerprint，状态一变授权即失效（需重新授权）。
4. Apply 必须先有有效授权与 `planHash`；Commit 只能引用成功的 Apply；Merge 只能引用 `verified` 的本地 CI。
5. `delivery-ci` 是**本地内容校验**，不是 GitHub Actions / 远端 CI/CD；当前没有远端 Push 能力。
6. 所有写动作都有幂等键或 `requestId`，前端重复点击不应产生第二条记录。

## 3. 四层信息架构的缺口

| 层 | 后端 | 桌面端现状 | UX-27 需要补 |
| --- | --- | --- | --- |
| Session | 完整 | 会话页是统计卡片堆叠；入口分散 | Review Context Bar + Session 内阶段导航 |
| Evidence | Diff / Finding / Evidence 完整 | 单文件 Unified 文本；无行号/锚点/Split | 文件与 Finding 导航、行级定位、Split、证据联动 |
| Decision | Decision / Validation / Conflict / Human Review 完整 | 三个独立页面，验证无独立主视图 | 统一决策与验证视图，明确提议/验证/人工裁决 |
| Delivery | 14 个端点完整 | **零 UI、零 API 绑定** | Gate / Approval / Apply / Commit / CI / Merge / Recovery / Audit 全链路 |

跨工作台：

- Agent Command Center 已能显示 Team Run 的 Worktree；`CreateTeamRunDialog` 已使用 `/projects/{id}/worktrees`。
- 但 Change Review 没有接收 `runId` / `worktreeId` 深链，也没有“返回来源 Run/Team”的入口。
- 旧 Change Review 路由必须保留，不能因为新工作台而破坏深链接。

## 4. 可复用资产

- `useChangeReviews.ts` 的请求守卫与 `reload` 模式。
- `change-reviews-api.ts` 的类型与写操作封装。
- `change-review-events.tsx` 的 SSE 断点续传、连接状态与事件去重。
- `ChangeReviewDiffPanel` 的 `focusPath` 跨页证据定位思路（只应用一次）。
- `workspace_change_digest`（Rust 侧脱敏采集）与 Digest → Session → Start 三步流程。
- `CreateTeamRunDialog` 的 Worktree 绑定 API。
- UX-23 Shell、UX-25 工作区布局持久化、UX-26 面板折叠/拖动模式。
- 后端 `change_review_contracts.py` 中的 Delivery 响应模型可直接生成 TS 类型。

## 5. 原型设计边界

- 原型文件：`docs/design/ux-27-change-review.html`。
- 覆盖 16 个场景：Session 列表、创建 Review、多 Worktree、Unified、Split、Finding 定位、Reviewer Evidence、冲突裁决、Validation 失败、等待人工审批、授权失效、Apply 部分失败、Commit + 本地 CI、Merge 完成、Recovery、Delivery Audit。
- 所有数据标注“演示数据”，不冒充真实审查/交付记录。
- 多 Worktree 在原型中明确标注为**设计目标**：当前 Digest API 只接受单个工作区的变更，Phase 2 需要先确认服务端聚合契约，不能靠前端拼接伪造。
- 不新增顶级工作台：Change Review 仍是既有工作区中的一个业务空间。
- 不重写状态机、不绕过审批、不自动 Push、不展示远端 CI 为已完成。

## 6. 风险与待确认

| 风险 | 处理 |
| --- | --- |
| 多 Worktree 聚合当前无后端契约 | 原型标注设计目标；生产实现前需确认 Digest 创建契约 |
| 大 Diff 性能 | 先复用原生渲染与文件级切换；确有需要再评估虚拟列表，不引入大型图编辑框架 |
| Diff 行号与摘录完整性 | 只按 `@@` 段头与真实行号渲染，不推断未提供的文件内容 |
| 授权失效解释 | UI 必须同时展示授权绑定 fingerprint 与当前 fingerprint，不用一句“已失效”掩盖原因 |
| 本地 CI 与远端 CI 混淆 | 统一文案“本地受控校验（非 GitHub Actions）”；未实现的 Push 不展示为完成 |
| 旧路由兼容 | 保留 `change-review-*` 全部 ViewName；新阶段导航内部映射旧页面 |
| 样式叠加 | UX-27 只新增 Change Review 命名空间样式，不继续向 `enterprise.css` 尾部追加覆盖 |

## 7. 本轮结论

Phase 0 审计完成。后端审查与交付能力足以支撑 UX-27，不需要修改业务状态机；主要缺口集中在桌面端的 Session 工作台、Diff/Finding 联动和 Delivery 全链路 UI。下一步先交付高保真原型并做视觉验收，通过后再进入生产实现。
