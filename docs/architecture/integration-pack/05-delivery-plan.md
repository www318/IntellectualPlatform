# 05 · 依赖图与开发任务清单

> 顺序原则：**先修数据基座，再做执行事件，再做专业界面，最后做分析/回放。**
> 不允许先做 Professional 页面再补事件表，否则页面只能展示假数据。

> 状态：P0-2/P0-3 与 P1 的 B06/C01/C05 已在 M1 落地，详见
> [06-m1-delivery.md](06-m1-delivery.md)。本文件的未勾选项仍按原顺序执行。

## 1. 依赖图

```mermaid
flowchart TD
  A[P0 基座<br/>迁移唯一源 / projects / 契约冻结] --> B[P1 执行核心<br/>harness / agent_versions / execution_runs]
  B --> C[P1 事件与计量<br/>run_events / SSE 游标 / run_id 归因]
  C --> D[P2 专业界面<br/>模式切换 / Runs / Live / Trace]
  A --> E[P2 Workspace<br/>Projects / 任务详情]
  D --> F[P3 分析<br/>Token / Cost / Performance]
  F --> G[P4 实验与学习<br/>Replay / Benchmark / Reports]
  E --> D
  C --> F
```

## 2. P0 · 基座（必须先完成）

| ID | 任务 | 落点 | 验收 |
| --- | --- | --- | --- |
| P0-1 | 迁移同步纳入 CI | 源仍是 `deployments/postgres/migrations`；已有 `scripts/sync_migrations.sh`；CI 跑 `diff -rq` | 两份目录字节一致；CI 在漂移时失败；禁止手改 Java 副本 |
| P0-2 | `projects` 表与 `project_id` 回填 | 新迁移 `V047`；给 `agent_conversations` / `agent_runs` / `artifacts` / `workflow_runs` 加可空 `project_id` | 旧数据 `project_id IS NULL` 可读；新数据必填（按租户默认项目） |
| P0-3 | OpenAPI 快照纳入 CI | `scripts/export_openapi.py` + `contracts/openapi/ipx-api-v1.json`；CI 跑 `--check` | 端点变更必须显式更新快照 |
| P0-4 | 执行事件契约冻结 | `contracts/json-schema/execution-run-event.v1.schema.json` + `proto/ipx/v1/execution.proto` | `tests/test_contracts.py` 校验 Schema；proto 可编译 |
| P0-5 | 权限码落库 | `permissions` 表新增 `workflow.*` / `harness.*` / `execution.*` / `trace.*` / `cost.*` | 管理台可分配；后端端点开始引用 |
| P0-6 | 盘点基线固化 | 本目录四份文档 + 两个附录 | 架构评审通过，作为后续唯一入口 |

> P0-1 不是形式主义：同一批 39 个迁移现在存在于两个目录，任何一边漏改都会让
> Java 启动迁移与 Compose Flyway 产生不同 Schema。

## 3. P1 · 执行核心与事件

### 3.1 执行配置

| ID | 任务 | 落点 | 验收 |
| --- | --- | --- | --- |
| B01 | `model_providers` / `model_profiles` | 新迁移 + `services/api/routers/agent.py`/models | 至少一个 OpenAI 兼容 provider 可由数据库配置 |
| B02 | `harnesses` / `harness_capabilities` | 新迁移 + `services/agent_runtime/harness.py`（新） | 内置 `native` Harness 可注册、可列出能力 |
| B03 | Harness Adapter 接口 | `services/agent_runtime/harness.py` | `start/step/cancel/resume/emit` 五个方法有契约测试 |
| B04 | `agent_versions` | 新迁移 + Agent CRUD | 保存内容变化才升版；Run 写 `agent_version_id` |
| B05 | Run 配置快照 | `agent_runs.definition_snapshot` | 修改 Agent 后旧 Run 的定义不变 |

### 3.2 统一 Run

| ID | 任务 | 落点 | 验收 |
| --- | --- | --- | --- |
| B06 | `execution_runs` + 回填 | 新迁移 + `services/api/routers/run.py`（新） | 四类历史 Run 可在统一列表出现 |
| B07 | 新 Run 双写 | `agent.py` / `workflow.py` / `team` / `collaboration` | 新 Run 先写索引再写明细；失败回滚 |
| B08 | 兼容视图 | `v_execution_runs` | 旧查询不改也能读到统一字段 |
| B09 | 取消/恢复 | `POST /api/runs/{id}/cancel`、resume | 取消幂等；终态不可再改 |

### 3.3 事件与计量

| ID | 任务 | 落点 | 验收 |
| --- | --- | --- | --- |
| C01 | `run_events` 表 + RLS | 新迁移 | 唯一键 `(tenant,run,sequence)`；跨租户不可见 |
| C02 | `EventSink` 先落库后广播 | `services/agent_runtime/events.py`（新） | 杀掉进程后事件仍可查 |
| C03 | GET SSE + 游标 | `services/api/routers/run.py` | `after`/`Last-Event-ID` 能续订；无重复无缺口 |
| C04 | 事件去重/乱序 | 写入 `ON CONFLICT`；读侧按 sequence | 重放不产生重复 UI |
| C05 | `model_usage` 归因 | 迁移 + `model_gateway/usage.py` | 新调用带 `run_id`；报表可分 Run |
| C06 | 价格与成本 | `pricing_versions` / `cost_records` | 同一 Run 的金额可复算 |
| C07 | 旧 SSE 兼容 | `agent_stream.py` 改为事件流包装 | 旧客户端至少一个版本可用 |

## 4. P2 · 双工作区与专业界面

| ID | 任务 | 落点 | 验收 |
| --- | --- | --- | --- |
| D01 | hash 路由 + 模式 | `desktop/src/router.ts`（新）、`modes.ts`（新） | 刷新保持路由；非法路由回退 |
| D02 | 模式切换 | `index.html`、`main.ts` | 切换不丢会话/终端/未保存文件 |
| D03 | 侧栏分组 | `main.ts` / `style.css` | 两种模式各自导航 |
| D04 | 共享 Run 详情 | `views/detail.ts`、`views/tasks.ts` | 同一 `run_id` 两种呈现 |
| D05 | Harness / Agent 配置页 | `views/harnesses.ts`、`views/agents.ts` | 可创建、发布、绑定 |
| D06 | Workflow Studio（Desktop） | `views/workflows.ts` | 先 JSON 编辑，后接画布（可选） |
| D07 | Live Observatory | `views/live.ts`（新） | 按 sequence 增量渲染，不轮询全量 |
| D08 | Trace Explorer | `views/trace.ts`（新） | 可按 run/trace 过滤，缺失序号提示 |
| D09 | Projects | `views/projects.ts`（新） | 项目切换影响 Run/Knowledge 过滤 |

> D01–D03 可以先于 C03 完成壳层，但 D07/D08 必须等 C01–C03；否则只能做静态演示。

## 5. P3 · 分析与实验

| ID | 任务 | 依赖 | 验收 |
| --- | --- | --- | --- |
| E01 | Token 分析 | C05 | 按 Run/Agent/Workflow/模型分组 |
| E02 | 成本分析 | C06 | 金额可追溯到价格版本 |
| E03 | 性能分析 | C01 | P50/P95、失败率、步骤耗时 |
| E04 | 预算与告警 | E02 | 超预算阻断/提醒可配置 |
| F01 | 回放 | C01/C03 | 只读事件，不重新调用模型 |
| F02 | Fork Run | B05/B06 | 新 run_id，父 Run 不变 |
| F03 | Benchmark | E01/E03 | 数据集 + 多配置对比 |
| F04 | 学习报告 | F03 | 可导出，关联 skill_candidates |

## 6. P4 · 完整交付

- 租户隔离回归、权限矩阵测试、RLS 渗透测试。
- 事件积压/断线/重复投递压测；`run_events` 增长与归档演练。
- macOS 签名与公证、企业部署文档、升级/回滚手册。
- 保留"专业模式关闭不影响后台执行"的验收用例。

## 7. 不建议现在做的事

| 事项 | 原因 |
| --- | --- |
| 把 77 张表拆到 8 个 PostgreSQL Schema | 改动跨 Java Flyway、Python 连接池、171 个端点；收益低 |
| 用 Rust 重写 API/执行内核 | 不解决 Harness/事件/成本问题，且现有 Python 测试覆盖高 |
| 同时重写 Desktop 为 React | 会阻塞双模式交付；先壳层后框架 |
| 先做 Trace/成本 UI 再补事件表 | 只能展示假数据，返工概率高 |
| 新建 Control Lab 数据库/服务 | 违反"单产品、单执行内核"结论 |

## 8. 风险登记

| 风险 | 触发条件 | 缓解 |
| --- | --- | --- |
| 迁移双源漂移 | 只改一个目录 | P0-1 + CI diff |
| Run 统一引入双写不一致 | 先写明细后写索引失败 | 同一事务；索引先写；对账脚本 |
| 事件表膨胀 | 高频 token 级事件 | 事件粒度到 step/model/tool，不落每个 token；90 天归档 |
| 成本算错 | 价格变更、币种、缓存 token | 价格版本快照；对账报表；单测覆盖 token 类型 |
| 模式切换丢状态 | `paint()` 重建视图 | D02 的持久面板与 dirty buffer |
| 权限只藏入口 | 前端守卫被绕过 | 每个端点后端复核 + 项目级过滤 |
| 旧 SSE 客户端断供 | 直接删 POST 流 | C07 保留一个版本周期 |
| 事件含敏感内容 | 模型原始输入进 payload | Schema 禁止字段 + 脱敏审查 + `trace.read_raw` |

## 9. 第一个可交付里程碑（建议）

**M1：可验证的统一执行底座**

- `projects`、`execution_runs`、`run_events`、`agent_versions` 四张表上线；
- 一次 Agent Run 从创建到结束，事件全部落库；
- `GET /api/runs/{id}/events?after=0` 能完整回放，断线重连不丢事件；
- `model_usage.run_id` 有值，能按 Run 汇总 Token；
- Desktop 仍用现有界面，但任务详情能显示事件序号与耗时（不要求新 UI）。

M1 通过后再开 D01–D03；在此之前不做 Trace/成本页面。
