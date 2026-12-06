# UX-27 Phase 2 — Change Review 生产实现验收

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`a412d17`（UX-26 Agent Command Center）
- 原型：`docs/design/ux-27-change-review.html`（16 场景，已视觉验收）
- 审计：`docs/design/UX-27-AUDIT.md`
- 本轮范围：Change Review Session 工作台、Diff 行级定位、交付控制台与真实 API 绑定。
- 未合并 `main`，未 push 远端，未修改后端业务状态机。

## 1. 生产实现

### Phase 2A — Command Center Layout

| 区域 | 实现 |
| --- | --- |
| Run Context Bar | 标题、真实 Session ID、状态、Digest / 策略 / 创建时间、文件进度 / Finding / 冲突 / 成本 |
| 阶段导航 | 会话 / 决策 / 冲突 / 人工审核 / 交付 / 执行轨迹 / 审查报告；沿用旧 ViewName 与深链 |
| 文件与 Finding 导航 | 冻结 Diff 文件列表、增删行数、Finding 计数与严重度；点击联动 Diff 与 Inspector |
| 中央审查区 | 执行控制、Diff、SSE 实时事件、Decision Runs |
| Inspector | 选中 Finding 详情、会话元数据、Reviewer 执行、成本、冲突组 |
| 面板收放 | 文件栏 / Inspector 可独立收起与恢复，状态写入 `localStorage` |

已知边界：本轮只实现收起/恢复，不实现拖拽调整宽度；窄窗口改为纵向堆叠。

### Phase 2B — Diff 与 Finding 定位

- Unified Diff 增加旧/新双行号，行号只由 `@@ -a,b +c,d @@` 段头推进。
- Split 模式按 hunk 内删除/新增配对，缺失一侧留空，不复制或推断内容。
- Finding 的 `startLine` / `endLine` 映射为行级高亮与 `code` 锚点；跨页证据文件优先定位，文件不在冻结 Diff 时回退首个文件并明确提示。
- 未挂载 Monaco：`src/editor.ts` 是全局单例，跨页挂载会销毁工作区编辑器。

### Phase 2C — 决策 / 冲突 / 人工审核聚合

- 会话页聚合真实 Agents、Findings、Conflicts、Costs 与 Decision Runs；缺失数据展示缺失态。
- 决策、冲突、人工审核继续使用既有独立页面与端点；本轮不重写这些状态机。
- Validation 仍在决策详情页展示（验证记录挂在被验证的 PROPOSED 决策上）；本轮没有新增独立 Validation 聚合端点，也没有伪造会话级验证进度。

### Phase 2D — 受控交付控制台

新增 `change-review-delivery` 视图，绑定以下真实端点：

- `GET /delivery-gate` 与 `GET /delivery-gate/authorizations`
- `POST /delivery-gate/authorizations`（APPROVE / WAIVE / REJECT，携带 `expectedFingerprint`）
- `POST /delivery-apply/plan`、`GET/POST /delivery-apply`
- `POST /delivery-commit`、`GET /delivery-commits`
- `POST /delivery-ci`（本地 SHA-256 内容校验，不是 GitHub Actions）
- `POST /delivery-merge`
- `GET /delivery-audit`、`GET /delivery-recovery-plan`
- `POST /delivery-recover`、`POST /delivery-cleanup`

界面遵守的服务端语义：

- 门禁指纹变化后旧授权明确标记失效，并要求按当前指纹重新授权。
- Apply 必须同时具备有效授权、可执行计划与 `planHash`；计划生成是只读操作。
- Commit 只能引用成功 Apply；Merge 只能引用本地校验 verified 的 Commit。
- 恢复/清理动作展示为追加记录，不删除历史；不执行远端 Push。
- 授权可选动作来自服务端 `allowedActions`，前端不提供未授权动作。

## 2. 自动化验收

| 项目 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npx vitest run` | 58 个测试文件 / 404 个测试全部通过 |
| `npm run build` | 通过 |
| Python 交付回归（gate / apply / commit / recovery） | 34 passed |
| 新增 Delivery UI 测试 | 阻断项、不可豁免/可豁免标记、指纹失效、缺少 Session ID |

## 3. 视觉与实机验收

| 项目 | 状态 | 说明 |
| --- | --- | --- |
| Phase 1 原型 1440 / 1280 / 1024、明暗 | 通过 | 见 `UX-27-PROTOTYPE-ACCEPTANCE.md` 与 `docs/design/ux-27/` |
| 生产页面 1440 / 1280 / 1024、明暗截图 | **BLOCKED** | 当前环境缺少可用登录态、在线设备与模型，无法进入真实会话与交付数据 |
| 真实 Tauri GUI | **BLOCKED** | 未启动桌面壳进行实机渲染 |
| 真实多 Agent Run / Delivery 全链路 | **BLOCKED** | 需要后端、设备与受控 Worktree；不以演示数据替代 |

本文件不宣称上述 BLOCKED 项已通过。

## 4. 已知限制

1. 未实现面板拖拽调整宽度，只实现收起/恢复与持久化。
2. 未引入图布局框架；Session 工作台使用原生布局与 `useMemo`，未做 50/100 节点性能夹具测试。
3. Validation 没有独立的会话级聚合页面；只在决策详情与服务端记录中呈现。
4. 交付时间线来自 `delivery-audit` 的步骤记录，不是并行执行泳道；没有推算进度。
5. 本地 CI 是内容 SHA-256 校验，不是 GitHub Actions；不存在远端 Push。
6. 新样式集中在 `desktop/src/change-review.css` 的 `cr-*` 命名空间，未继续向 `enterprise.css` 追加覆盖；`style-guard` 已显式放行该文件。

## 5. 变更文件

- `desktop/src/app/ChangeReviewSessionPage.tsx`
- `desktop/src/app/ChangeReviewDiffPanel.tsx`
- `desktop/src/app/ChangeReviewContextBar.tsx`（新增）
- `desktop/src/app/ChangeReviewDeliveryPage.tsx`（新增）
- `desktop/src/app/ChangeReviewDeliveryPage.test.tsx`（新增）
- `desktop/src/app/ChangeReviewWorkbenchNav.tsx`
- `desktop/src/app/change-reviews-api.ts`
- `desktop/src/app/hooks/useChangeReviews.ts`
- `desktop/src/app/dispatch.ts`
- `desktop/src/router.ts`
- `desktop/src/modes.ts`
- `desktop/src/main.tsx`
- `desktop/src/app/style-guard.test.ts`
- `desktop/src/change-review.css`（新增）
