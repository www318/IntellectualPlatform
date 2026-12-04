# Agent Team Observability 工程现状审计

**日期**: 2026-12-04
**范围**: Batch 4 (B4-00) 前置审计

---

## 一、审计结论

**现有基础设施已经覆盖约 70% 的需求**，不需要新建 Trace 表或 Metrics 系统。缺口集中在：

1. **父子 Agent Trace Context 传递** — 未实现
2. **Temporal Activity 重试的 Span 关联** — 部分实现
3. **Agent 专属 Prometheus 指标** — 缺失
4. **Incident 关联模型** — 缺失

---

## 二、逐项审计

### 1. OpenTelemetry 集成

| 项目 | 状态 | 说明 |
|------|------|------|
| OTel SDK | ✅ 已有 | `services/observability.py`，可选启用 (`IPX_OTEL_ENABLED`) |
| OTLP 导出 | ✅ 已有 | `IPX_OTEL_ENDPOINT`，HTTP 协议 |
| 自动埋点 | ✅ 已有 | FastAPI + httpx |
| 手动 Span | ✅ 已有 | `services.observability.span()` |

**结论**: 不需要新建 OTel 集成。

### 2. trace_id / span_id

| 项目 | 状态 | 说明 |
|------|------|------|
| `traces` 表 | ✅ 已有 | V057，OpenTelemetry 兼容格式 |
| `spans` 表 | ✅ 已有 | V057，`span_type` 包含 `delegation`/`workflow`/`model`/`tool` |
| RLS | ✅ 已有 | FORCE ROW LEVEL SECURITY |
| 查询 API | ✅ 已有 | `services/api/routers/traces.py` |

**结论**: 不需要新建 Trace/Span 表。

### 3. Parent/Child Trace Context 共享

| 项目 | 状态 | 说明 |
|------|------|------|
| `create_delegation()` 传递 trace_id | ❌ 未实现 | 无 trace_id 参数 |
| `ParentAgentWorkflow` 生成 trace_id | ❌ 未实现 | 无 trace 逻辑 |
| `ChildAgentWorkflow` 继承 trace_id | ❌ 未实现 | 无 trace 逻辑 |
| `execute_delegated_child_activity` 记录 Span | ❌ 未实现 | 无 Span 创建 |

**结论**: 需要在 B4-02 实现 Trace Context 传递。

### 4. Temporal 重试关联

| 项目 | 状态 | 说明 |
|------|------|------|
| `operation_key` | ✅ 已有 | `agent_activity_operations` 表 |
| `attempt_count` | ✅ 已有 | 每次重试递增 |
| 每次尝试独立 Span | ❌ 未实现 | 无 Span per attempt |
| 共享业务操作标识 | ✅ 已有 | `operation_key` |

**结论**: 需要在 B4-03 实现 Span per attempt。

### 5. Cost Ledger -> Agent Run 关联

| 项目 | 状态 | 说明 |
|------|------|------|
| `cost_entries.agent_run_id` | ✅ 已有 | V056 |
| `model_usage` 关联 | ✅ 已有 | V019 |
| 预算预留关联 | ✅ 已有 | `delegation_budget_reservations.run_id` |

**结论**: 成本关联已完备，不需要修改。

### 6. Outbox 事件处理耗时

| 项目 | 状态 | 说明 |
|------|------|------|
| `occurred_at` | ✅ 已有 | 事件创建时间 |
| `published_at` | ✅ 已有 | 投递时间 |
| 处理耗时计算 | ⚠️ 可推导 | `published_at - occurred_at` |
| Dead letter 时间 | ✅ 已有 | `dead_lettered_at` |

**结论**: 已有时间戳，可推导耗时，不需要额外字段。

### 7. Prometheus Exporter

| 项目 | 状态 | 说明 |
|------|------|------|
| 基础 Metrics | ✅ 已有 | `services/metrics.py`，零依赖 |
| HTTP 指标 | ✅ 已有 | `ipx_http_requests_total`, `ipx_http_request_seconds` |
| LLM 指标 | ✅ 已有 | `ipx_llm_tokens_total`, `ipx_llm_calls_total` |
| Outbox 指标 | ✅ 已有 | `ipx_outbox_pending` |
| Agent 指标 | ❌ 缺失 | 无 `agent_runs_total`, `agent_delegations_total` 等 |

**结论**: 需要在 B4-06 补充 Agent 专属指标。

### 8. 重复监控数据模型

| 模块 | 用途 | 与 V057 关系 |
|------|------|-------------|
| `packages/observability_core/trace.py` | Eval 检索指标 | 独立，不冲突 |
| `services/observability.py` | OTel 埋点 | 独立，不冲突 |
| `services/metrics.py` | Prometheus | 独立，不冲突 |
| V057 `traces`/`spans` | 持久化查询 | 主存储 |

**结论**: 无重复数据模型，各模块职责清晰。

---

## 三、现有资产清单

### 数据库表

| 表 | 迁移 | 用途 | 可复用 |
|----|------|------|--------|
| `traces` | V057 | 完整因果链 | ✅ |
| `spans` | V057 | 操作段 | ✅ |
| `cost_entries` | V056 | 成本流水 | ✅ |
| `model_usage` | V019 | Token 用量 | ✅ |
| `agent_activity_operations` | V107 | Activity 幂等 | ✅ |
| `delegation_budget_*` | V103 | 预算 | ✅ |
| `outbox_events` | V004 | 事件投递 | ✅ |

### 代码模块

| 模块 | 用途 | 可复用 |
|------|------|--------|
| `services/observability.py` | OTel 埋点 | ✅ |
| `services/metrics.py` | Prometheus | ✅ |
| `services/api/routers/traces.py` | Trace 查询 | ✅ |
| `packages/observability_core/trace.py` | Eval 指标 | ✅ |

---

## 四、缺口清单

| 缺口 | 优先级 | 实现阶段 | 说明 |
|------|--------|----------|------|
| 父子 Trace Context 传递 | P0 | B4-02 | `create_delegation()` → Workflow → Activity |
| Activity 重试 Span | P0 | B4-03 | 每次 attempt 独立 Span，共享 `operation_key` |
| Agent Prometheus 指标 | P1 | B4-06 | `agent_runs_total`, `agent_delegations_total` 等 |
| Incident 关联模型 | P1 | B4-07 | 统一异常事件 |
| 成本归属查询 API | P1 | B4-04 | Parent/Child 成本分布 |
| 状态机一致性监控 | P1 | B4-05 | 四套状态机异常检测 |

---

## 五、实施建议

1. **不新建 Trace/Span 表** — 复用 V057
2. **不新建 Metrics 系统** — 扩展 `services/metrics.py`
3. **不新建 Cost Ledger** — 复用 V056
4. **新建模块**: `services/observability/` — Agent 专属追踪逻辑
5. **新建测试**: `tests/agent_team_observability/` — 验收测试

---

## 六、核心原则确认

| 原则 | 实现方式 |
|------|----------|
| Observability 不改变业务结果 | 追踪代码 try/except，失败不影响执行 |
| 监控故障不导致任务失败 | `services/observability.py` 已有 no-op 降级 |
| 不重复造轮子 | 复用 V057/V056/metrics.py |
| 不修改历史迁移 | 只新增迁移 |
| 租户隔离 | RLS 已在 V057 启用 |
