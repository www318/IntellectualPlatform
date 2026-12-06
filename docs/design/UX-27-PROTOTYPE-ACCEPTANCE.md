# UX-27 Phase 1 — 高保真原型视觉验收

- 分支：`codex/e2e-04b-desktop-orchestration`
- 原型：`docs/design/ux-27-change-review.html`
- 审计：`docs/design/UX-27-AUDIT.md`
- 本轮范围：**只读审计 + 高保真原型**。未修改任何生产代码。
- 所有运行、Diff、Reviewer、指纹、交付记录均为演示数据，页面持续显示“演示数据 · 非真实审查/交付”。

## 1. 交互与状态

| 能力 | 实现 |
| --- | --- |
| 16 场景切换 | 底部状态条按钮，或键盘 `←` / `→` |
| 明暗主题 | 标题栏与底部控制条均可切换 |
| 窄窗口 | 一键隐藏会话导航，验证 1024 布局 |
| 面板收放 | 会话、文件导航、Inspector 可独立收起/恢复 |
| 阶段导航 | 审查 / 决策 / 验证 / 审批 / 交付 / 审计，映射对应场景 |
| 文件与 Finding | 点击文件或 Finding 联动 Diff、行级高亮与 Inspector |
| Diff 模式 | Unified / Split 可切换；Finding/Evidence 场景保留所选模式 |
| 旧路由兼容 | 阶段条保留“深链兼容 · 旧页面仍可直达”提示 |

## 2. 场景验收

| # | 场景 | 结果 | 关键验证 |
| --- | --- | --- | --- |
| 1 | Session 列表 | 通过 | 会话、来源→目标、状态、变更、更新时间；无重复页面标题 |
| 2 | 创建 Review | 通过 | 范围→Reviewer→创建三步；单工作区边界与脱敏说明 |
| 3 | 多 Worktree | 通过 | Worktree 卡片与汇总表；明确标注“设计目标，当前无服务端聚合契约” |
| 4 | Unified Diff | 通过 | 双行号、增删底色、hunk、冻结 Digest 说明 |
| 5 | Split Diff | 通过 | 双栏配对、行号、行级高亮；窄窗口内部滚动 |
| 6 | Finding 定位 | 通过 | 行级高亮、F-01 锚点、定位卡片、Inspector 同步 |
| 7 | Reviewer Evidence | 通过 | 证据定位、置信度、关联 Decision / Validation / 交付影响 |
| 8 | 冲突裁决 | 通过 | 成员 Finding、四类裁决、理由、版本锁与追加式历史 |
| 9 | Validation 失败 | 通过 | 4 项检查、失败断言、不可豁免阻断、交付入口禁用 |
| 10 | 人工审批 | 通过 | 门禁 blocker、可豁免标记、fingerprint、授权历史 |
| 11 | 授权失效 | 通过 | 当前指纹 vs AUTH-003 绑定指纹，明确失效原因 |
| 12 | Apply 部分失败 | 通过 | 计划表、3/4 写入、EACCES 失败文件、重试/恢复入口 |
| 13 | Commit + 本地 CI | 通过 | Commit 父提交、文件范围、4/4 SHA-256、非 GitHub Actions 说明 |
| 14 | Merge 完成 | 通过 | 合并提交、HEAD after、分支图、未 push 远端说明 |
| 15 | Recovery | 通过 | 一致性断链、只读恢复计划、三类恢复动作 |
| 16 | Delivery Audit | 通过 | 8 步时间线、计数、一致性、本地交付边界 |

## 3. 视觉验收环境

| 环境 | 结果 | 说明 |
| --- | --- | --- |
| 1440 × 900 · Dark | 通过 | 16 个场景全部截图 |
| 1440 × 900 · Light | 通过 | 16 个场景全部截图 |
| 1280 × 800 · Dark | 通过 | Unified / Split / Finding / Approval / Apply / Audit |
| 1024 × 800 · Dark | 通过 | 自动隐藏会话导航；无页面级横向溢出 |

自动检查结果：

- `pageerror`：0
- `console error`：0
- `document` / `#app` 横向溢出：0
- 页面出现 `undefined` 文本：0

截图目录：[docs/design/ux-27](file:///Volumes/Samsung%20SSD%20860%20EVO%20500G%20Media/IntellectualPlatform/docs/design/ux-27)

## 4. 验收中发现并修复的问题

| 问题 | 修复 |
| --- | --- |
| 1024 下隐藏会话栏后，主区被自动放入 0px 列，Diff 消失 | 为 rail / side / main 与 files / center / inspector 显式指定 grid column |
| Split Diff 最小宽度 760px，双栏被裁切 | 收窄到 500px，工具栏路径 `flex:1` 可收缩 |
| Audit 时间线第四列挤占，阶段标签竖排 | 时间线改为整宽，阶段并入事件详情 |
| 门禁 blocker 的 `strong` 与说明文字重叠 | 修正 `.blocker .body` 为块级 |
| 冲突页在 1440 双栏过窄，成员文字逐字换行 | 冲突成员与裁决改为整宽纵向排列 |
| 列表 / 新建页出现重复页面标题 | 移除页内重复标题，统一由 Run Context Bar 承担 |
| Apply 记录在 Commit 场景显示为部分成功的 A-0091 | 区分 A-0090（成功）与 A-0091（部分失败），场景间保持一致 |

## 5. 明确未宣称的能力

1. 多 Worktree 汇总尚未有服务端 Digest 契约；原型只展示设计方向，不作为已实现能力。
2. 未运行真实 Tauri GUI、真实登录态、在线设备或模型；这些验收保持 **BLOCKED**。
3. 未接入真实审查、Reviewer、Validation、Delivery 数据；所有数字均为演示数据。
4. 未实现远端 Push 或 GitHub Actions；原型统一标注“本地受控校验 / 未 push 远端”。
5. 本轮原型阶段未修改生产代码；生产实现的 typecheck / Vitest / build 结果见 `UX-27-ACCEPTANCE.md`。

## 6. 下一道门禁

原型视觉验收通过后，才进入 Phase 2+ 生产实现：

- 以 Session 为中心重组 Change Review 工作台，保留全部旧路由。
- 先接现有 Diff / Finding / Decision / Validation / Conflict / Human Review 数据。
- 再补 Delivery 的 Gate / Authorization / Apply / Commit / Local CI / Merge / Recovery / Audit UI 与 API 绑定。
- 生产实现完成后执行 typecheck、Vitest、build 与真实 Tauri 验收；缺少真实条件时明确记录 BLOCKED。

当前状态：**用户已确认原型**，Phase 2 生产实现已开始；未合并 main。
