# UI-17 — Agent 指挥中心体验升级

> 基线：`origin/main` @ `453f592`（样式清理提交）。
> 本文记录 UI-16 指挥中心的现状审计、本轮升级范围、真实数据契约、验收结果与
> 仍受限制的项目。UI-17 是新的体验阶段编号，原因见下。

## 1. 编号说明

`docs/design/UI-16-AUDIT.md` 已经使用 **UI-16** 表示「Agent 工作台审计」以及随后的
指挥中心 / 团队 / 拓扑 / Trace 四个基础阶段。为了避免同一编号对应两套范围，本轮
体验升级从 **UI-17** 开始，后续建议顺延：

| 原建议 | 实际编号 | 主题 |
| --- | --- | --- |
| UI-16 | **UI-17** | Agent 指挥中心体验升级（本轮） |
| UI-17 | UI-18 | Development Workspace |
| UI-18 | UI-19 | Change Review 可视化审查 |
| UI-19 | UI-20 | Agent 对话体验 |
| UI-20 | UI-21 | 跨工作台联动 |
| UI-21 | UI-22 | 产品级视觉验收 |

## 2. 审计结论（UI-17-00）

已有能力直接复用，没有重写：

- Team / Task / Run 数据：`/agent/runs`、`/runs/{id}/tree`；
- 实时事件：`/runs/{id}/events` 的 SSE + sequence 续传（`useRealtimeEvents`）；
- 共享 UI：`PageHead`、`Button`、`EmptyState`、`ErrorState`、`LoadingState`、
  `Tabs`、`TraceFeed`；
- 画布：纯 SVG 拓扑、父子委派实线、失败红虚线、50%–150% 缩放；
- Inspector：概览 / 事件 / 沙箱 / 结果四个页签；
- 页面路由与五个工作台的归属保持不变。

审计发现的功能缺口与处理：

| 缺口 | 处理 |
| --- | --- |
| 三列宽度固定，不能收起/拖拽/恢复 | 新增布局偏好（本地持久化、拖拽、收起、重置） |
| 画布只能按钮缩放，不能拖拽平移、键盘缩放、定位选中 | 增加平移、中心锚定缩放、`+/-/0`、定位按钮、首次适配 |
| 首次进入不会自动适配，5 秒刷新可能重置观察位置 | 按根任务只适配一次；刷新不重置 |
| Inspector 没有 Token、成本、权限、模型、Harness、工作树 | 新增真实指标区与缺失标识 |
| 时间线只有根运行事件，子 Agent 事件只在 Inspector | 页面统一订阅活跃子 Agent 并合并时间线 |
| 多运行事件按 sequence 排序，跨 run 不可比 | 改为按真实时间排序，sequence 仅作同刻次序 |
| 点击时间线/检查器不能把画布定位到节点 | 选中变化时仅在节点离开视口时滚动定位 |
| 新事件没有视觉反馈，也无法区分“当前 Agent” | 节点短暂高亮 + 时间线「全部 / 当前」范围 |
| 全局布局面板可能与页面 Inspector 同时挤占画布 | 该视图下全局布局面板只保留偏好，不占栅格 |
| 1024px 三列不可用 | ≤1080px 改为纵向堆叠、整页滚动 |

## 3. 真实数据契约

| 字段 | 来源 | 缺失时的表现 |
| --- | --- | --- |
| 状态、任务、Agent、层级、父子/委派 ID | `/runs/{id}/tree` | 空状态 |
| 创建/更新时间、执行时长 | tree 的 `created_at` / `updated_at` | 显示已有时间，不伪造 |
| 权限模式 `permission_mode` | `/agent/runs/{id}` | 「未提供」 |
| 模型 `model` / `model_profile_name` | `/agent/runs/{id}` | 「未提供」 |
| Harness | `/agent/runs/{id}` 的 `harness_id` | 只显示真实 ID；无 ID 时「未提供」 |
| Token | `/runs/{id}/events` 中 `execution.usage.reported` 的 prompt + completion | 「未提供」 |
| 成本 | `/costs?limit=500` 按 `agent_run_id` 归集 | 账本无记录时「未提供」 |
| 审批 / 续跑次数 | `/agent/runs/{id}` | 「未提供」 |
| 工作树 | 当前运行记录没有该字段 | 明确标注「未提供」 |
| 任务依赖边 | 指挥中心的 Agent Run 数据没有依赖字段 | 不绘制；只画真实父子委派 |

约束：

- 没有新增或修改后端写接口；
- 没有把 mock 数据当作运行数据；
- Token 为 0 与「没有用量事件」是两种状态，后者显示「未提供」；
- 成本账本没有匹配条目时不用 `$0` 冒充。

关于连线：实线表示父子委派，红虚线表示失败委派；本轮没有渲染任务依赖边，
因为现有数据源没有可验证的依赖关系，伪造连线会误导用户。

## 4. 实施清单

| 子任务 | 内容 | 状态 |
| --- | --- | --- |
| UI-17-00 | 审计现有页面、数据契约、组件复用面 | 完成 |
| UI-17-01 | 四区布局、拖拽调宽、收起、持久化、重置 | 完成 |
| UI-17-02 | 画布平移、中心锚定缩放、适配、键盘、选中定位 | 完成 |
| UI-17-03 | 节点运行状态、状态点、耗时、子节点数、新事件高亮 | 完成 |
| UI-17-04 | Inspector 指标区、权限/模型/Harness/缺失字段、跨页入口 | 完成 |
| UI-17-05 | 并行时间线、多 Agent 真实事件、全部/当前范围 | 完成 |
| UI-17-06 | 实时事件与选中联动、断线提示、选中不丢失 | 完成 |
| UI-17-07 | Run / Trace / Task 跨页定位 | 完成 |
| UI-17-08 | 性能上限、键盘操作、浏览器多尺寸与明暗验收 | 完成（Tauri 实机见第 7 节） |

## 5. 修改文件

- `desktop/src/app/pages/AgentCommandCenterPage.tsx`
- `desktop/src/app/pages/AgentCommandCenterPage.test.tsx`
- `desktop/src/app/pages/agent-command-center/AgentTreeCanvas.tsx`
- `desktop/src/app/pages/agent-command-center/AgentInspector.tsx`
- `desktop/src/app/pages/agent-command-center/ExecutionTimeline.tsx`
- `desktop/src/app/pages/agent-command-center/api.ts`
- `desktop/src/app/pages/agent-command-center/types.ts`
- `desktop/src/app/pages/agent-command-center/panel-prefs.ts`（新增）
- `desktop/src/app/pages/agent-command-center/panel-prefs.test.ts`（新增）
- `desktop/src/app/shell/Shell.tsx`
- `desktop/src/app/ui/TraceFeed.tsx`
- `desktop/src/enterprise.css`

未纳入提交：`.screenshots/`（本地验收产物）、`docs/engineering/mad-02-00-contract-audit.md`、
`docs/engineering/multi-agent-dev-audit.md`。

## 6. 验证结果

### 6.1 静态与测试

| 项目 | 结果 |
| --- | --- |
| `npm run typecheck` | 通过 |
| `npm test -- --run` | 55 个文件 / 370 个用例全部通过 |
| `npm run build` | 通过（仅 Vite 既有 chunk 体积提示） |

新增覆盖：

- 面板收起/恢复不影响中央画布；
- 时间线「全部 / 当前 Agent」范围切换；
- 点击泳道选中子 Agent 并过滤其事件；
- Token、成本、权限来自真实接口；
- 布局偏好的范围夹取、损坏存储回退、读写恢复。

### 6.2 浏览器验收（Chromium via Playwright）

截图目录：`.screenshots/ui17-command-center/`

| 截图 | 场景 | 结果 |
| --- | --- | --- |
| `01-1440-light-default.png` | 1440×900 明色四区 | 5 节点 / 4 边 / 8 时间线事件；无横向溢出 |
| `02-1440-light-child.png` | 选中 Frontend | Inspector 显示 4,580 Token、$0.0081、只读权限 |
| `03-1440-light-selected-scope.png` | 当前 Agent 范围 | 时间线从 8 条收敛到 3 条，选中保持 |
| `04-1440-light-collapsed.png` | 收起导航与详情 | 中央画布 1130px，恢复按钮可用 |
| `05-1440-dark.png` | 1440×900 暗色 | 四区、节点、指标、时间线可读 |
| `06-1280-light.png` | 1280×800 | 导航 190 / 画布 493 / 详情 280；时间线 206 高 |
| `07-1024-light-top.png` | 1024×768 顶部 | 纵向堆叠，画布 759 宽，无横向溢出 |
| `08-1024-light-bottom.png` | 1024×768 滚到底部 | Inspector 指标与详情完整 |

补充测量：所有场景 `horizontalOverflow=false`，页面无 console error / pageerror。
1440×900 下画布高 378、时间线高 248；1280×800 下画布高 320、时间线高 206。

### 6.3 交互核对

- 画布：拖动空白平移；`+ / - / 0` 缩放与适配；「定位」把选中节点居中；
- 面板：拖拽分隔条调宽，刷新后恢复；「重置布局」回到默认宽度；
- 双向定位：节点 ↔ 时间线泳道 ↔ Inspector 选中一致；新事件只做短暂高亮，
  不抢用户选择；
- 断线：根运行与子运行连接状态分开显示；时间线顶部提示异常，已收到的事件保留；
- 跨页：Inspector 可直接打开完整运行与 Trace，画布双击打开运行详情。

## 7. 受限与 BLOCKED

| 项目 | 状态 | 原因 |
| --- | --- | --- |
| Tauri 实机验收 | **BLOCKED** | 本轮在 Chromium 完成渲染与交互验收；自动化环境没有启动 Tauri WebView 窗口，未做像素级实机断言。实机需按同一组尺寸与明暗再走一次。 |
| 工作树字段 | 未提供 | 当前运行记录没有 worktree 字段，UI 明确显示「未提供」。 |
| Harness 展示名 | 部分 | 只有 `harness_id`，没有可用的展示名，按真实 ID 显示。 |
| 任务依赖连线 | 不实现 | 指挥中心数据没有依赖关系；只画父子委派，避免伪造。 |
| 超大树性能 | 部分 | 子 Agent 事件订阅上限 8 条；超出部分仍可在 Inspector 查看。未做节点/行虚拟化。 |
| 1024px 全部同屏 | 不支持 | 纵向堆叠并整页滚动，保证每块完整可用，而不是压缩三列。 |

## 8. 后续建议

1. 若后端愿意补充只读字段，可把 worktree、harness 展示名、token/cost 直接并入
   `/runs/{id}/tree`，减少 Inspector 的二次读取。
2. 在 UI-18 Development Workspace 中复用本轮的面板偏好与选中联动模式。
3. 产品级视觉验收阶段补 Tauri 实机截图与性能基线。
