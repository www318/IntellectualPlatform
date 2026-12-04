# Agent Team 回归策略

**建立日期**: 2026-12-04
**用途**: Batch 3.1 验收中的回归测试策略

---

## 回归测试层级

### L1: 核心回归 (每次提交必须通过)

```
tests/agent_runtime/durable_delegation/    81 tests
tests/test_schema_version.py                3 tests
────────────────────────────────────────────────────
合计                                       84 tests
```

### L2: 扩展回归 (每次 PR 必须通过)

```
tests/agent_runtime/                      146 tests
tests/test_outbox_relay.py                  8 tests
tests/test_eventbus.py                      5 tests
────────────────────────────────────────────────────
合计                                     159 tests
```

### L3: 全量回归 (每日/发布前)

```
tests/                                    全部 (排除已知失败)
```

## 验收标准

| 指标 | 目标 | 测量方式 |
|------|------|----------|
| L1 通过率 | 100% | pytest |
| L2 通过率 | 100% | pytest |
| 新增测试 | ≥ 81 (Batch 3) | 测试计数 |
| 迁移副本一致 | 100% | diff 检查 |
| 无新增 lint 错误 | 0 | read_lints |
| 重复创建子运行 | 0 | 并发测试 |
| 重复预算结算 | 0 | 幂等测试 |
| 跨租户泄漏 | 0 | 安全测试 |

## 故障注入验收

| 故障场景 | 预期行为 | 验证方式 |
|----------|----------|----------|
| COMMIT 前崩溃 | 全部回滚 | 事务测试 |
| Dispatcher 崩溃 | 事件可恢复 | Lease 测试 |
| Activity 超时 | UNKNOWN 标记 | 幂等测试 |
| 父任务取消 | 子任务保护 | 取消测试 |
| 重复投递 | 幂等处理 | Workflow ID 测试 |

## 禁止事项

1. **禁止跳过 L1 测试** 直接合并
2. **禁止修改已发布迁移** (V001–V109)
3. **禁止在 Workflow 中使用** `datetime.now()` / `random` / 直接 IO
4. **禁止将 UNKNOWN 当作 FAILED** 处理
5. **禁止用预算估算值代替真实成本**
