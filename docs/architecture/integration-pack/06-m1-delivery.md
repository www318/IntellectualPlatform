# 06 · M1 交付记录：统一执行底座

> 本文件记录 2026-11-30 实际落地的 M1。`01–05` 保留为 M1 前的盘点与设计基线，
> 最新实现状态以本文件为准。

## 1. 已应用迁移

| 迁移 | 内容 | 状态 |
| --- | --- | --- |
| `V047__projects_and_execution_core.sql` | `projects`、`model_providers`、`model_profiles`、`harnesses`、`harness_capabilities`、`agent_versions`、`execution_runs` | ✅ 已应用 |
| `V048__run_events_and_usage_attribution.sql` | `run_events`、`project_id` 回填列、`agent_runs.agent_version_id`、`model_usage` 归因列 | ✅ 已应用 |
| `V049__run_permission_mode.sql` | `agent_runs/execution_runs.permission_mode`（已有迁移，本次同步 Java 副本） | ✅ 已应用 |
| `V050__agent_runtime_binding.sql` | `agent_definitions.harness_id/model_profile_id/system_prompt` | ✅ 已应用 |

- `services/api/database.py::REQUIRED_SCHEMA_VERSION` 已提升到 **50**。
- `scripts/sync_migrations.sh` 已同步 Java `resources/db/migration`，两份目录一致。
- `docs/architecture/integration-pack/drafts/` 只剩 V051（价格与成本），尚未应用。

当前规模（含后续 Harness Center）：**43 个迁移、85 张表、195 个路由声明**
（OpenAPI 149 paths / 194 ops）。
`appendix-api-routes.md`、`appendix-db-tables.md` 与
`contracts/openapi/ipx-api-v1.json` 已按当前代码重新生成。

## 2. 新增 API

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/api/projects` | 当前租户项目列表 |
| POST | `/api/projects` | 创建项目（管理员；slug 唯一） |
| GET | `/api/projects/{project_id}` | 项目详情 |
| GET | `/api/runs` | 统一 Run 列表（本人；管理员可看租户内） |
| GET | `/api/runs/{run_id}` | Run 摘要 + Agent 运行详情 |
| GET | `/api/runs/{run_id}/events?format=json&after=N` | 分页事件（回放/轮询） |
| GET | `/api/runs/{run_id}/events?format=sse` | SSE 回放 + 跟随运行 |
| GET | `/api/agents/{agent_id}/versions` | Agent 不可变配置版本（B04） |
| GET | `/api/inbox` | 「需要你」收件箱（审批 / 等待确认 / 近期失败） |
| GET | `/api/team-runs/{run_id}/board` | Team Run 看板（四列 + 任务明细） |
| PATCH/DELETE | `/api/model-providers/{id}` | 供应商更新/删除 |
| POST | `/api/model-providers/{id}/profiles` | 在供应商下创建 Profile |
| PATCH/DELETE | `/api/model-profiles/{id}` | Profile 更新/删除 |

事件流约定：

- 事件信封字段由服务端补齐：`event_id`、`event_type`、`tenant_id`、`source`、
  `aggregate_id=run_id`、`aggregate_version=sequence`、`occurred_at`、`payload`。
- SSE 的 `id:` 就是 `sequence`；客户端重连带 `Last-Event-ID` 或 `?after=N`。
- 只有本人或管理员可读；跨租户一律 404。
- 运行终态（`succeeded` / `failed` / `cancelled`）后，SSE 在补完事件后关闭。

## 3. 事件写入

实现：`services/api/execution_events.py`。

- 每次 `emit()` 先调用 `append_run_event()`，写入成功后才转发给原 `on_event`。
- `sequence` 用 `UPDATE execution_runs SET next_sequence=next_sequence+1 ... RETURNING`
  原子分配，避免 `MAX(sequence)` 并发竞争。
- 写事件用独立连接，不占用 Agent 主事务；并行步骤不会在同一个 psycopg 连接上交错。
- `delta`（token 级增量）不落库；step/model/tool 级事件才进入历史。
- 运行失败但未产生 `done` 事件的分支（规划异常、审批无人可处理）会补写
  `execution.run.failed`，保证索引状态与事件一致。

内部事件 → 执行事件：

| 内部 `type` | `event_type` | 备注 |
| --- | --- | --- |
| `run` | `execution.run.queued` / `started` | 由状态决定 |
| `plan` | `execution.plan.created` | payload 带步骤 id/tool，最多 50 条 |
| `step_started` | `execution.step.started` | |
| `step_finished` | `execution.step.succeeded` / `failed` / `skipped` / `waiting_approval` | payload 的 status 是步骤状态；只有 `waiting_approval` 会改 Run 索引状态 |
| `answer` | `execution.answer.ready` | 只记字符数与引用数，不存全文 |
| `done` | `execution.run.succeeded` / `failed` / `cancelled` / `waiting_approval` / `queued` | 终态更新索引 |
| `error` | `execution.run.failed` | 错误截断到 2000 字符 |
| `team_started` | `execution.team.started` | Team Run 首次写入 `execution_runs(kind='team')` |
| `team_task_started` | `execution.team.task.started` | payload 带 task_key/title/agent_id |
| `team_task_finished` | `execution.team.task.succeeded` / `failed` | 单任务失败不把整个 Run 标记失败 |
| `team_done` | `execution.team.succeeded` / `failed` | 团队汇总状态更新索引 |

Schema 与 Proto 已同步补充 `execution.plan.created`、`execution.answer.ready`、
`execution.step.skipped`、`execution.step.waiting_approval`。

## 4. Token 归因

- `record_usage()` 新增 `run_id` / `agent_execution_id` / `step_id`，写入 `model_usage`。
- Agent 路径的规划器（`planner_for`）与问答（`knowledge_answer` /
  `knowledge_answer_streaming`）已把 `run_id` 透传到 Model Gateway。
- 历史数据保持 `NULL`（未归因），不猜测。
- 价格版本与 `cost_records` 仍在 V051 草案，未应用。

## 4.5 B04：Agent 版本快照

- `services/api/agent_versions.py`：计算「有效配置」（定义 + 已启用的工具绑定），
  与最新版本比较；配置变化才写新版本，相同配置不重复升版。
- `POST /api/agents` 后生成 v1；`PUT /api/agents/{id}/tools/{tool_id}` 后生成新版本。
- 新 Run 创建时调用 `run_snapshot()`，写入 `agent_runs.agent_version_id` 与
  `definition_snapshot`；恢复旧 Run 不覆盖原快照。
- `GET /api/agents/{id}/versions` 返回版本列表（`tool_ids` + `policy`）。
- 修复点：JSONB 列经 API 连接包装后以字符串返回，版本比较必须先解析 JSON，
  否则每次 Run 都会误判为配置变化、生成新版本。

## 5. 代码落点

```text
services/api/execution_events.py         # 事件映射、写库、sequence、索引状态
services/api/routers/runs.py             # Run 查询 + SSE/JSON 事件流
services/api/routers/projects.py         # 项目 CRUD
services/api/routers/agent.py            # 创建索引、事件落库、run_id 透传
services/model_gateway/usage.py          # model_usage 归因列
services/model_gateway/answer.py         # 答案用量带 run_id
services/model_gateway/planner.py        # 规划用量带 run_id
services/api/routers/common.py           # 问答包装透传 run_id
services/api/agent_versions.py           # 有效配置比较 + 版本快照 + Run 快照
deployments/postgres/migrations/V047–V050
tests/test_run_events.py                 # 5 个用例
tests/test_agent_versions.py             # 2 个用例
```

## 6. 验证

- `python3 -m pytest tests/test_run_events.py -q` → **5 passed**
  （事件序列、JSON 回放、SSE `Last-Event-ID`、租户隔离、Run 用量归因）。
- `python3 -m pytest tests/test_agent_stream.py -q` → **13 passed**（原链路不回退）。
- `python3 -m pytest tests/test_agent_versions.py -q` → **2 passed**
  （配置变化才升版、Run 绑定版本与工具快照、租户隔离）。
- `python3 -m pytest tests/ -q` → **677 passed, 2 skipped**（全量）。
- `python3 -m pytest tests/test_agent_runtime.py tests/test_agent_approval_handoff.py
  tests/test_llm_planner.py tests/test_model_gateway.py tests/test_autonomy.py -q`
  → **36 passed**。
- `python3 scripts/validate_contracts.py` → 通过（含新增事件枚举）。
- `python3 scripts/export_openapi.py --check` → 快照与代码一致。
- 迁移在测试库从零应用成功；`run_events` 唯一键 `(tenant_id, run_id, sequence)` 生效。

## 7. 仍未完成（不要误读为已实现）

| 项 | 现状 |
| --- | --- |
| Workflow / Collaboration 的 Run 索引 | Team Run 已接入（kind=team）；Workflow/Collaboration 仍是旧表 |
| Harness Adapter | native 规划接缝与失败语义已完成（见 09）；Codex/OpenHands 执行循环未实现 |
| Model Profile 实际调用 | Profile 进入版本快照与事件，但 Model Gateway 仍读全局 env |
| Agent 版本编辑 UI | 后端版本与 Harness 绑定已完成；Desktop/Web 还没有配置入口 |
| 价格 / 成本 / 预算 | V051 草案，未应用 |
| 事件 fan-out | SSE 直接轮询 `run_events`（0.5s），没有 Redis/Kafka 广播 |
| Desktop 消费事件流 | 已升级为 fetch-stream SSE，支持断线续读、指数退避与轮询降级 |
| 项目 ACL | 仅租户隔离 + 管理员创建，还没有项目成员表 |
| 事件归档 | 只有索引与保留策略设计，未实现归档任务 |

## 8. 下一步

1. `B07`：Workflow / Collaboration 运行写 `execution_runs` 并复用同一事件写入器。
2. 让 Model Gateway 按 `model_profile_id` 真正选择模型。
3. `V051`：价格与成本账本，随后再做 Token & Cost 页面。
4. 后置：OSC 7501 终端集成、多机执行目标选择、Computer Use。

## 9. M1x 增量（2026-11-30）

- **Run 权限模式**：`permission_mode` 进入 `agent_runs` / `execution_runs` 与
  `execution.run.started` 事件；恢复 Run 沿用旧模式。`read_only` 只允许 LOW 工具
  （执行器拒绝 + 策略收紧），`auto` 只对 CRITICAL 触发审批。
- **需要你收件箱**：`GET /api/inbox` 聚合 pending approval、无审批的
  `waiting_approval` 运行与近 7 天失败；Desktop 页面可批准/拒绝并跳转运行。
- **Agent Team**：Team Run 写 `execution.team.*` 事件，`GET /api/team-runs/{id}/board`
  提供看板；Desktop 支持按事件回放并高亮对应任务。
- **模型服务**：`model_providers.py` 补齐供应商/Profile 的更新与删除，`auth_ref`
  仅接受大写环境变量名；Desktop「模型服务」页面提供全生命周期管理。
- **Desktop SSE**：fetch 流 + `after` 游标续读，指数退避重连，连续失败降级轮询；
  任务详情事件区改为时间线并显示连接状态。
- 验证：4 个新测试文件共 9 个用例通过；OpenAPI 快照 149 paths；Desktop
  typecheck/build 通过。后置项：OSC 7501、多机执行目标、Computer Use。

> D01–D03 已于同日完成，见 [07-desktop-modes.md](07-desktop-modes.md)。
