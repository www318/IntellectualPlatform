# E2E-06-01a：经验事件采集（Experience Collection）验收记录

> 环境：本地 Docker Compose（edge `:18000`、api、device-gateway、identity、postgres、
> rabbitmq、outbox-relay、experience-worker）。
> 数据库 schema：`V140 -> V141`（`V141__experience_events.sql`）。
> 输入：E2E-06-00 只读审计（`docs/engineering/e2e-06-00-learning-audit.md`）中
> 的缺口 G1「Delivery / Team / Change Review 终态没有事件」。

## 1. 目标

E2E-06 的第一块砖：**把已经发生的可信终态变成可重放、可追溯的证据**。本阶段只做
采集与存档，不做归纳、不打置信度、不检索、不注入。

1. **复用现有事件设施**：业务事务内写 `outbox_events`，由 outbox-relay 投递，
   消费端落 `experience_events`；不新建消息中间件、不新建第二套 Memory 系统。
2. **不阻塞主路径**：发布失败只记日志并回滚到 `SAVEPOINT`，业务事务照常提交。
3. **幂等**：`(tenant_id, dedupe_key)` 唯一键吸收 at-least-once 重复投递。
4. **不存原始内容**：payload 只有 ID、状态、计数与哈希；发布器统一裁剪。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `deployments/postgres/migrations/V141__experience_events.sql` | 新增 `experience_events`（追加式证据层、RLS、只授 `SELECT, INSERT`） |
| `services/experience/publisher.py` | 统一信封 + 字段/长度/绝对路径裁剪 + `SAVEPOINT` 隔离后写 outbox（失败不抛、不污染业务事务） |
| `services/experience/__init__.py` | 导出 `EVENT_TYPE / build_payload / dedupe_key / emit` |
| `services/ingestion_worker/experience_jobs.py` | 消费 `ipx.experience.events`，`ON CONFLICT DO NOTHING` 落库 |
| `services/outbox_relay/relay.py` | `DEFAULT_ROUTES` 增加 `ipx.experience.event.v1 -> ipx.experience.events` |
| `deployments/compose/compose.yaml` | 新增 `experience-worker` 服务 |
| `services/change_review/service.py` | 审查终态 `review.completed` / `review.failed` |
| `services/change_review/delivery/apply.py` | `delivery.applied` / `delivery.apply_failed` |
| `services/change_review/delivery/commit.py` | `delivery.committed` / `delivery.ci_verified` / `delivery.ci_failed` / `delivery.merged` |
| `services/change_review/delivery/recovery.py` | `delivery.recovery_succeeded/partial/failed`、`delivery.cleanup_completed/partial/failed` |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION` 140 → 141 |
| `tests/test_experience_events.py` | 发布器契约、路由、消费幂等、真实交付链路事件 |
| `tests/test_change_review_sessions.py` | 多 Agent 审查闭环追加 `review.completed` 断言 |

没有任何现有端点、状态机或表结构被修改；事件与业务行**同事务**提交。

## 3. 数据模型

`experience_events`（证据层，不含业务外键）：

| 列 | 说明 |
| --- | --- |
| `id` | 事件行主键 |
| `tenant_id` | 租户（RLS 隔离依据） |
| `source_type` / `source_id` | 来源对象类型与 ID（`delivery_apply`、`delivery_commit`…） |
| `event` | 事件名（`delivery.applied`…） |
| `dedupe_key` | `source_type:source_id:event[:suffix]`，`UNIQUE(tenant_id, dedupe_key)` |
| `project_id` / `session_id` / `worktree_id` | 作用域坐标，**故意不建外键**：证据必须在业务行被删后仍可审计 |
| `actor_user_id` | 触发终态的用户 |
| `payload` | 完整信封（裁剪后的 summary） |
| `occurred_at` / `ingested_at` / `created_at` | 业务时间 / 落库时间 |

授权只有 `GRANT SELECT, INSERT`：历史不能被事后 UPDATE/DELETE 改写。

## 4. 事件契约

```json
{
  "dedupe_key": "delivery_commit:<uuid>:delivery.committed",
  "source_type": "delivery_commit",
  "source_id": "<uuid>",
  "event": "delivery.committed",
  "tenant_id": "<uuid>",
  "project_id": "<uuid|null>",
  "session_id": "<uuid|null>",
  "worktree_id": "<uuid|null>",
  "actor_user_id": "<uuid|null>",
  "occurred_at": "2026-12-05T19:44:18Z",
  "summary": {"branch": "ipx/e2e-06-01a", "file_count": 1}
}
```

裁剪规则（`services/experience/publisher.py`）：

| 规则 | 行为 |
| --- | --- |
| 禁止字段名 | `prompt`、`messages`、`content`、`diff`、`patch`、`token`、`secret`、`password`、`authorization`、`path`、`local_path`、`workspace`、`git_root` 递归丢弃 |
| 绝对路径 | 正则命中即整段替换为 `[path removed]` |
| 字符串长度 | 单值 500 字符，列表最多 200 项 |
| 信封大小 | 超过 8 KB 时 summary 替换为 `{"truncated": true}` 并记录 `summary_bytes` |
| 去重键长度 | 最长 200 字符 |

接线点（全部在业务 `db.commit()` 之前，同一事务）：

| source_type | event | 触发时机 |
| --- | --- | --- |
| `change_review_session` | `review.completed` / `review.failed` | 审查终态 / 编排异常 |
| `delivery_apply` | `delivery.applied` / `delivery.apply_failed` | Apply 状态写定后 |
| `delivery_commit` | `delivery.committed` | Commit 记录写入后 |
| `delivery_ci_run` | `delivery.ci_verified` / `delivery.ci_failed` | CI 记录写入后（成功与失败都留痕） |
| `delivery_merge` | `delivery.merged` | Merge 记录写入后 |
| `delivery_recovery` | `delivery.recovery_succeeded` / `delivery.recovery_partial` / `delivery.recovery_failed` | 回滚 / 单文件还原（含预检阻断） |
| `delivery_cleanup` | `delivery.cleanup_completed` / `delivery.cleanup_partial` / `delivery.cleanup_failed` | Worktree 清理后 |

## 5. 消费端

1. outbox-relay 认领未投递行 → 投递到 `ipx.experience.events`（`DEFAULT_ROUTES`）；
2. `experience-worker` 以 `prefetch_count=1` 消费；
3. `store_event` 校验 tenant / source / event / dedupe_key，`source_id` 必须是 UUID，
   然后 `INSERT ... ON CONFLICT (tenant_id, dedupe_key) DO NOTHING`；
4. 重复投递 → `rowcount=0`，返回 0，不产生副本；
5. 解析失败（非 JSON / 无 `data`）→ 丢弃并返回 0，不做无意义重试；
6. 落库异常 → 带 `x-attempts` 重新入队（上限 `IPX_EXPERIENCE_MAX_ATTEMPTS`，默认 5），
   到上限才放弃并记 ERROR；成功与放弃都 `basic_ack`，毒消息不会阻塞队列。
   不用 `requeue=True` 原地重投，避免同一条坏消息反复抢占队首。

## 6. 真实验收

设备 `27cacd73-abe6-4cd1-adef-2b104aa1c73d`（macOS 运行时在线），真实 HTTP +
真实设备工具，确定性 Decision 让门禁 ready（不调用模型），Worktree 由真实
`git worktree add` 创建、与主仓库共享同一 Git common dir。

### 6.1 第一轮：Apply → Commit → CI → Cleanup

会话 `613ad200-26b2-43d8-8e89-6673f440036c`，Worktree `06a00000-...-000000000002`，
分支 `ipx/e2e-06-01a`，单文件 `services/change_review/delivery/exceptions.py`：

```text
plan ready=true, files=1, planHash 确认后 apply status=applied
commit 4b1b932e-... parent_matches_expected=true
ci result=verified, checks=1
cleanup status=partial（目录已移除；分支未合并 → 保留，符合 05e 设计）
```

`experience_events`（经真实 outbox → RabbitMQ → worker）：

```text
delivery_apply    delivery.applied            {"status":"applied","files":1,"applied":1,"failed":0}
delivery_commit   delivery.committed          {"branch":"ipx/e2e-06-01a","file_count":1,"parent_matches_expected":true}
delivery_ci_run   delivery.ci_verified        {"result":"verified","checks":1,"failed":0}
delivery_cleanup  delivery.cleanup_partial    {"status":"partial","path_removed":true,"branch_removed":false}
```

### 6.2 第二轮：Apply → Rollback（失败恢复经验）

会话 `6058da8c-b934-431d-bfad-624c36d3e1fd`，Worktree `06a00000-...-000000000003`，
分支 `ipx/e2e-06-01a-rb`：

```text
apply status=applied
devices 回读：目标文件出现 probe 行
rollback status=recovered（modified 1，beforeSha256 还原）
回读：git diff 为空、git status 干净、HEAD 内容不含 probe 行
cleanup status=removed（目录 + 分支都释放）
```

```text
delivery_apply     delivery.applied            {"status":"applied","files":1,"applied":1,"failed":0}
delivery_recovery  delivery.recovery_succeeded {"kind":"ROLLBACK_APPLY","status":"recovered","files":1,"failed":0,"modified":1,"added":0}
delivery_cleanup   delivery.cleanup_completed  {"status":"removed","path_removed":true,"branch_removed":true}
```

### 6.3 幂等（真实重放）

把已投递的 `delivery.committed` outbox 行置回未投递，让 relay 重新投递：

```text
experience_events total = 7（前后一致）；delivery.committed 仍为 1 行
```

### 6.4 审查终态

`tests/test_change_review_sessions.py::test_multi_agent_review_closed_loop`
跑完整 4 Agent + Reviewer 编排（假模型），断言 outbox 中恰有一条
`review.completed`，`session_id` / `status` / `findings` 与审查结果一致。

## 7. 验收中发现并修复的问题

| 现象 | 根因 | 处理 |
| --- | --- | --- |
| 4 条事件已 `published_at`，`experience_events` 一直为空，`ipx.outbox.unrouted` 积压 11 条 | 运行中的 `outbox-relay` 是**旧镜像**，`DEFAULT_ROUTES` 只有 2 条 document 路由，经验事件全部落到兜底队列 | 重建 outbox-relay；把 4 条 outbox 行的 `published_at` 置空后重投，全部正确入队落库；清理兜底队列（11 条历史不可投递消息） |
| — | 该旧镜像同时说明 E2E-06-00 审计里「memory 事件无消费者」的判断成立：`ipx.memory.extraction.requested.v1` 之前也一直走兜底队列 | 重建 relay 后 memory / knowledge_graph 路由同时生效（不在本阶段验收范围） |

> 结论：事件层本身没有缺陷，问题在部署物版本；这也是「事件已发布但证据缺失」这类
> 静默失败必须靠真实链路验收才能暴露的例子。

## 8. 安全约束

- payload 不含原始 Prompt、Diff、文件内容、密钥与绝对路径（发布器统一裁剪，测试断言）；
- `source_id` 必须是 UUID，无法治理的消息直接丢弃；
- 证据层只允许追加与读取，没有 UPDATE/DELETE 授权；
- 事件不携带任何权限语义：后续阶段不得让 Memory 修改 Tool Policy / Files Scope / 审批权限；
- 跨租户由 RLS + `tenant_id` 双重约束，relay 的认领/确认走 `SECURITY DEFINER` 函数，不弱化 RLS。

## 9. 回归

```bash
python3 -m pytest tests/change_review tests/test_change_review_*.py \
                 tests/test_experience_events.py tests/test_memory_pipeline.py \
                 tests/test_schema_version.py tests/test_contracts.py -q   # 277 passed
python3 -m pytest tests/test_outbox_relay.py tests/test_ingestion_worker.py \
                 tests/test_agent_memory.py tests/test_memory_governance.py -q  # 28 passed
python3 scripts/export_openapi.py --check                             # up to date（无 API 变更）
python3 scripts/check_migration_integrity.py                          # 迁移需随本次提交入库
```

## 10. 遗留问题

1. **Merge 事件**只由服务端测试覆盖（`delivery.merged`）：05d 的真实合并发生在本阶段
   之前，本轮没有再真实切换主 checkout 的合并目标分支。
2. `review.failed` 由服务端异常分支覆盖，未做真实现场复现。
3. `delivery.ci_failed` / `delivery.apply_failed` / `delivery.cleanup_failed` 由测试覆盖，
   真实环境只跑到了成功与 partial 分支。
4. `experience_events` 目前**没有读取端点**，UI 与后续提取阶段直接读库；读取端点留到
   E2E-06-02/06-03 与治理一起设计，避免先暴露一个无治理的原始证据接口。
5. 历史 `ipx.outbox.unrouted` 积压已清理；若其他环境存在同类积压，需要单独确认来源
   （本次清理的 11 条均为旧路由缺失导致，不涉及业务数据）。
