# ADR-0001：单一执行内核、统一 Run 索引与执行事件存储

- 状态：Proposed（随 Architecture Integration Pack v1 评审）
- 日期：2026-11-30
- 相关：`docs/architecture/integration-pack/`、`docs/engineering-baseline.md`

## 背景

产品架构修订 v2.0 引入 **Workspace + Professional Workbench** 双工作区，并要求
Trace、Token、费用、回放。仓库现状是：

- 单 PostgreSQL（`public` + RLS），Flyway `V001–V046`，77 张表；
- Python 执行内核（`agent_runtime` / `workflow_engine` / `team`），Java 身份，Go 网关；
- 已有四类可执行记录：`agent_runs`、`workflow_runs`、`agent_team_runs`、`collaboration_runs`；
- SSE 只在请求进程内推送，没有事件表、sequence 或 `Last-Event-ID`；
- `model_usage` 不能归因到 Run；没有价格与成本表；
- Desktop 是 Tauri + 原生 TS，不是 React。

若按 v2.0 文档字面执行（per-domain PostgreSQL Schema、Rust 统一后端、React 重写），
会同时改数据库、语言与前端框架，风险和周期都不可控。

## 决策

1. **保持一个 PostgreSQL 数据库与 `public` schema**，继续用 `tenant_id + RLS`
   做隔离；不拆 per-domain Schema。域边界通过表所有权与代码模块约束。
2. **不新建第二套执行内核**。Python 执行内核继续服务 Agent / Workflow / Team；
   Harness 以 Adapter 形式接入，不复制执行循环。
3. **新增 `execution_runs` 作为统一 Run 索引**，`id` 与子类型 run id 相同；
   现有四张 run 表保留为明细，先双写、后切读，不重命名。
4. **新增 `run_events` 作为执行事件事实源**。写入顺序固定为：
   业务状态 + 事件同一事务落库 → 提交 → 广播。客户端用 `(run_id, sequence)`
   续订，`sequence` 由 `execution_runs.next_sequence` 原子分配。
5. **Token/费用归因到 Run**：`model_usage` 增加 `run_id` 等字段，新增
   `pricing_versions` / `cost_records`；历史数据保持 `NULL`（未归因），不猜测。
6. **Desktop 双模式先在现有 Shell 上实现**（hash 路由 + 模式切换 + 状态保持）。
   React / React Flow 迁移单独立项，不与双模式绑定。
7. **Rust 继续做检索内核**，不承担业务 API 或执行内核。

## 后果

正面：

- 不破坏 171 个现有 OpenAPI 操作与 77 张表；
- Professional 页面有真实事件与成本数据可读；
- Desktop 可以在不重写的情况下交付双工作区；
- 事件可回放、可断线续订，关闭桌面不影响后台执行。

负面/成本：

- 需要短期双写（`execution_runs` + 子表、两套工具账本），并做对账；
- `run_events` 需要保留策略与归档；
- 价格的正确性依赖 `pricing_versions` 的维护流程；
- 统一索引完成前，跨类型 Run 查询仍需兼容视图。

## 备选方案

| 方案 | 不采用的原因 |
| --- | --- |
| 新建 Control Lab 数据库/服务 | 违反单产品、单执行内核；双份成本与事件 |
| 按 v2.0 直接拆 8 个 Schema | 迁移、连接池、RLS、171 个端点同时改动，收益不足 |
| Rust 重写执行内核 | 不解决 Harness/事件/成本问题，现有测试覆盖高 |
| 先重写 React 再做双模式 | 阻塞 P2/P3，且 Monaco/xterm 生命周期需重做 |
| 直接用 `outbox_events` 当执行事件流 | 发件箱是集成投递，不保证按 Run 有序，也不能作为回放源 |
