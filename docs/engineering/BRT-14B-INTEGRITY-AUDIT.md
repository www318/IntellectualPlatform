# BRT-14B Fix Loop Integrity Audit

状态：**部分修复，生产安全门禁仍未满足**。基线 `4cbb83b`，审计日期 2026-12-08。

## 实际调用链

`POST /api/teams/{team_id}/fix-loops` 选择同租户 Team 中按名称匹配的 Browser QA 与 Workspace Coder，读取 `agent_runs` 中的源 Run，按 `tenant_id` 和 `run_id` 查找最新 ready `qa-verdict`，通过 `artifact_read` 取内容，解析 FAIL 后构造 `fix → regression`，调用 `team_runtime.execute_team_run`。源 Run 事件只在 Team Run 完成后回链。

Artifact 表已有 `tenant_id`、`workspace_id`、`agent_id`、`run_id`、`version`、`sha256`、`metadata_json`，可作为可信服务端记录使用；当前入口只查询 verdict 的 `id`，未把这些字段用于校验。Team 运行器支持 `repository_id`、`workspace_id` 和任务级 `worktree_id`，但 Fix Loop 调用没有传入这些上下文。

## 门禁审计

| 门禁 | 已有机制 | 当前缺口 |
| --- | --- | --- |
| FIX-01 源 QA Run | 同租户查询、Run 创建用户或管理员授权 | 未校验 `agent_id` 与 Team QA 成员、终态 `succeeded`、浏览器任务执行证据 |
| FIX-02 Verdict 证据 | Artifact 服务端存储有版本、归属和 SHA256 | 未校验 verdict Artifact 的 agent/workspace，FAIL 中的 evidence ID、Browser task 与源 Run 血缘 |
| FIX-03 业务幂等 | V151 唯一 claim + 路由插入业务 claim；争用方返回既有 Team Run | 已对单版本默认 generation 接线；API 进程在 claim insert 后、Team Run 首次提交前崩溃会回滚 claim。Team Run 持久化后重试可恢复；不同 generation 尚未开放 |
| FIX-04 工作空间 | Fix Loop 要求请求显式提供两个独立 Worktree；路由验证源 QA Run 的 Project/Task/Device/Repository/Workspace，并逐个验证两个 Worktree 归属和 ready 状态 | 调用方需先在同一任务上创建两个隔离 Worktree；真实设备执行与 Scope 审计尚未通过在线验收 |
| FIX-05 回归快照 | QA 指令要求新浏览器任务和 Artifact | 无服务端验证修复后工作树、应用实例、Browser task、新 verdict 指向同一代码快照 |

## 结论与实施顺序

FIX-04/05 仍是阻断项：源 QA Run 尚未保存并验证可用于 Coder 的独立授权 Worktree；也没有可信服务端 Build Execution / Application Instance / Browser Task 快照血缘。不能以提示词或模型自报 snapshot ID 代替此证明。BRT-14C 在这些门禁落地前保持 BLOCKED。

## 本轮已落实的入口收紧

`run_fix_loop` 现在要求源 Run 的 `agent_id` 等于该 Team 的 Browser QA 成员，且源 Run 状态为 `succeeded` 或 `completed`。最新版 verdict Artifact 必须由同一 QA Agent 发布；每个 FAIL 必须引用至少一个 ready、有 SHA256、且 `run_id` 等于源 QA Run 的 Artifact。跨租户、伪造 ID、引用其他 Run 的证据会被拒绝。这些检查只证明服务端 Artifact 归属，**尚不能证明引用的证据确实来自浏览器任务，或对应修复后的代码版本**。

## 本轮验证

- V151 已在本机 PostgreSQL 应用，Flyway 当前版本为 151。
- `browser_fix_loop_claims` 的两项唯一约束存在，RLS 与 FORCE RLS 均启用。
- `tests/unit/test_fix_loop.py` 在真实 PostgreSQL 测试夹具上通过：13 passed。
- API 模块 `py_compile`、迁移双目录 `cmp`、`git diff --check` 通过；OpenAPI 已导出 412 paths。
- Fix Loop API 契约现在要求 `worktree_ids` 恰好两个，顺序为 Coder、Regression QA。源 Worktree 只用于验证上下文，不会分配给任一子任务。
- 尚未覆盖 20 并发请求、Temporal/进程中断恢复和不同租户反证；Team 执行是请求内同步调用，不能把它描述成独立持久化队列。
