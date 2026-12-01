# IPX Architecture Integration Pack v1

对应产品架构修订方案 **v2.0（Integrated Workspace + Professional Workbench）**。
本包不引入新产品概念，只回答一个问题：

> 以仓库里**真实存在**的代码、数据库和契约为起点，如何演进到 v2.0，而不产生第二套后端、第二套数据或第二个执行内核。

盘点日期：2026-11-30。所有结论以当时仓库内容为准；规划中的能力会明确标注，不当作已实现。

> **M1 + D01–D03 已落地（2026-11-30）**：V047/V048 已应用，`projects`、
> `execution_runs`、`run_events`、用量归因与 Agent 版本快照已上线；Desktop 已支持
> Workspace / Professional 双模式与任务事件面板；Harness Center 与 Agent→Harness
> 绑定已落地。详见 [06-m1-delivery.md](06-m1-delivery.md)、
> [07-desktop-modes.md](07-desktop-modes.md)、[08-harness-center.md](08-harness-center.md)、
> [09-agent-harness-binding.md](09-agent-harness-binding.md)。
> `01–05` 保留为 M1 前的盘点与设计基线。

## 先看三个结论

1. **单产品、单库、单执行内核成立。** M1 已补上 Project、统一 Run 索引、
   执行事件存储与 Token 归因；Harness Adapter、Agent 版本写入、价格/成本账本
   仍未实现，不能当成已完成。
2. **不要按 v2.0 文档直接建 per-domain PostgreSQL Schema 或 Rust 统一后端。**
   现状是 PostgreSQL `public` + RLS、Python 执行内核、Java 身份、Go 网关。
   先补表和边界，再谈 Schema 拆分与语言迁移；否则会同时改数据库、语言和部署。
3. **Desktop 不是 React。** 它是 Tauri 2 + 原生 TypeScript（`desktop/src/main.ts` 约 3950 行）。
   双模式应先在现有 Shell 上实现；React/React Flow 迁移必须是独立立项，不能混在
   "模式切换"里。

## 阅读顺序

| 文档 | 内容 | 回答的问题 |
| --- | --- | --- |
| [01-inventory.md](01-inventory.md) | 现状盘点 | 仓库里到底有什么、跑在哪、缺什么 |
| [02-domain-mapping.md](02-domain-mapping.md) | 领域映射与边界决策 | v2.0 的八个领域分别落在哪，哪些边界必须先钉死 |
| [03-data-and-events.md](03-data-and-events.md) | 数据与执行事件 | Run 如何统一、事件如何先落库再广播、断线如何续订 |
| [04-desktop-modes-and-routes.md](04-desktop-modes-and-routes.md) | 桌面双工作区 | Workspace / Professional 如何切换、路由与权限怎么落 |
| [05-delivery-plan.md](05-delivery-plan.md) | 依赖图与任务清单 | 按什么顺序做、每阶段的验收标准 |
| [06-m1-delivery.md](06-m1-delivery.md) | M1 实际交付 | 已上线的表、API、事件与验证；未完成项 |
| [07-desktop-modes.md](07-desktop-modes.md) | Desktop 双工作区 | hash 路由、模式切换、状态保持、任务事件面板 |
| [08-harness-center.md](08-harness-center.md) | Harness Center | Harness / 模型注册 API 与桌面配置页 |
| [09-agent-harness-binding.md](09-agent-harness-binding.md) | Agent → Harness | 绑定 API、适配器边界、快照与失败语义 |
| [appendix-api-routes.md](appendix-api-routes.md) | HTTP 路由清单 | 现有 173 个端点声明 |
| [appendix-db-tables.md](appendix-db-tables.md) | 数据库表清单 | 现有 77 张表分别由哪个迁移创建 |
| [appendix-er.md](appendix-er.md) | ER 图 | 现状主链路与目标增量 |
| [drafts/](drafts/) | DDL 草案 | 仅剩 V051（价格与成本），未纳入 Flyway |

配套契约（已加入仓库）：

- `contracts/openapi/ipx-api-v1.json`：从 FastAPI 导出的 OpenAPI 快照（148 paths / 193 operations，Harness 后）。
- `contracts/json-schema/execution-run-event.v1.schema.json`：统一执行事件 JSON Schema。
- `proto/ipx/v1/execution.proto`：同一事件的 Protobuf 草案（尚未接入运行时）。

## 决策记录

- [ADR-0001：单一执行内核、统一 Run 索引与执行事件存储](../../adr/0001-single-execution-core-and-event-store.md)

## 状态图例

| 标记 | 含义 |
| --- | --- |
| ✅ 已实现 | 有代码路径、有测试或可运行入口 |
| 🟡 部分实现 | 有数据结构或单条链路，但缺统一入口/缺一侧 |
| ⛔ 未实现 | 只有设计文档，仓库里没有对应实现 |
| ⚠️ 需决策 | 现有实现与新架构冲突，必须先定边界 |

## 目标目录（不是"Rust Workspace"）

v2.0 文档列出的"最终 Rust Workspace 目录"不采用：**不新建统一 Rust 后端**。
Rust 继续承担检索内核（`engines/rust-executor`，经 ctypes 调用），业务 API 与执行内核
保持在 Python/Java/Go 的现有分工。本轮只新增以下落点：

```text
services/api/routers/projects.py       # 项目 CRUD（P0）
services/api/routers/runs.py           # 统一 Run 查询 / 事件流 / 取消（P1）
services/api/routers/harness.py        # Harness / Model Profile（P1）
services/agent_runtime/harness.py      # Adapter 接口 + 内置 native
services/agent_runtime/events.py       # EventSink：先落库再广播
desktop/src/router.ts                  # hash 路由（P2）
desktop/src/modes.ts                   # Workspace / Professional 导航（P2）
contracts/json-schema/execution-run-event.v1.schema.json
proto/ipx/v1/execution.proto
```

## 本包**不做**什么

- 不新建 Control Lab / Professional 专属数据库或第二套 Agent 服务。
- 不把现有 77 张表改名或迁到 per-domain schema。
- 不在本轮把 Desktop 重写为 React。
- 不伪造 Harness、Trace、Cost 的"已完成"状态；缺失项进入任务清单。

## 如何复核本包

```bash
# API 快照（需在仓库根目录；--check 不会改文件）
python3 scripts/export_openapi.py --check

# 迁移与表数量
find deployments/postgres/migrations -name 'V*.sql' | wc -l
rg -o --no-filename "CREATE TABLE (IF NOT EXISTS )?[a-z_]+" deployments/postgres/migrations \
  | sed -E 's/CREATE TABLE (IF NOT EXISTS )?//' | sort -u | wc -l

# 桌面端技术栈（应看到 tauri / xterm / monaco，没有 react）
cat desktop/package.json
```
