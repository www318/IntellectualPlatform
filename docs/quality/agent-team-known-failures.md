# Agent Team 已知失败归档

**建立日期**: 2026-12-04
**用途**: Batch 3.1 验收中排除已有问题，聚焦新增回归

---

## 已知失败 (Pre-existing)

| 测试文件 | 测试名 | 失败原因 | 影响 | 状态 |
|----------|--------|----------|------|------|
| `tests/test_approval_resume.py` | `test_failed_step_keeps_the_same_shape_on_the_resume_path` | `uncertain` vs `failed` 状态不匹配 | 状态转换逻辑 | 待修复 |
| `tests/test_collaboration_reconcile.py` | `test_reconcile_rejects_child_from_another_tenant` | FK 约束 `fk_agent_runs_agent_tenant` 违反 | 测试数据隔离 | 待修复 |

## 环境依赖问题

| 问题 | 影响范围 | 说明 |
|------|----------|------|
| MCP 测试需要外部服务 | `tests/test_mcp_http_services.py` | 无 MCP 服务时全部 ERROR |
| 测试数据库并发 | 多个 pytest 进程 | 已通过 `ipx_test_{pid}` 解决 |
| `requires_approval` 列类型不匹配 | 部分 `test_delegation_limits.py` | stash pop 后暴露的 schema 漂移 |

## Batch 2 遗留限制

| 限制 | 说明 | 影响 |
|------|------|------|
| `invoke_with_budget` 未覆盖全部 7 个模型调用点 | 只在 `services/model_gateway/budget_guard.py` 中 | 部分调用绕过预算 |
| `estimate_tokens` 是 `len//4` | 粗略估算 | 不精确 |
| 价格版本未在预留时锁定 | 预留使用调用方估算成本 | 价格变动影响历史预留 |
| `ck_agent_runs_child_has_version` 是 NOT VALID | 约束未强制执行 | 旧数据可能不合规 |
| 恢复是函数不是定时进程 | `recover_expired()` / `reconcile_once()` | 需外部调度 |

## Batch 3 遗留限制

| 限制 | 说明 | 影响 |
|------|------|------|
| Replay 测试是简化版 | 无真实 Temporal Server | 无法验证真实 Replay |
| `test_approval_resume.py` 状态不匹配 | `uncertain` vs `failed` | 已有 bug |
