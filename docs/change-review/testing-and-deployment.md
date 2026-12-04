# 测试与部署

## 测试矩阵

| 层 | 位置 | 覆盖 |
|---|---|---|
| 领域单测/集成 | `tests/change_review/**` | Reviewer、冲突裁决、验证器、RLS |
| 契约集成 | `tests/test_change_review_decision_api.py` | 列表/详情/Run 列表/证据/源决策 |
| 契约集成 | `tests/test_change_review_conflict_api.py` | 列表/详情/分页/隔离 |
| 契约集成 | `tests/test_change_review_human_review_api.py` | 裁决/并发/幂等/授权/审计 |
| 前端组件 | `desktop/src/app/*.test.tsx` | 页面渲染、空态、错误、409、幂等文案 |
| 前端契约 | `change-reviews-contract.test.ts` | 读取 `contracts/*.json` 锁字段 |
| 路由 | `desktop/src/router.test.ts` | `view + 单 id`、复合键编解码 |
| E2E | `e2e/tests/*.spec.ts` | 真实 API + 真实 PostgreSQL + 真实浏览器 |

## 运行

```bash
# 后端（需要 PostgreSQL 127.0.0.1:55432）
python3 -m pytest tests/test_change_review_decision_api.py \
  tests/test_change_review_conflict_api.py \
  tests/test_change_review_human_review_api.py \
  tests/change_review tests/context_security tests/test_sql_adapter.py -q

# 前端
cd desktop && npm run typecheck && npm test

# E2E（依赖 compose edge :18000 与 desktop dev :1420）
npx playwright test -c e2e
```

E2E 使用系统 Chrome（`channel: "chrome"`），无需下载 Chromium。

## 测试数据

- 后端：`tests/fixtures/change_review/factories.py` 提供租户/会话/Run/
  Agent/Finding/Decision/Conflict/Resolution 构造器，以及 normal、conflict、
  validated、validation_failed 四个场景。
- E2E：`e2e/helpers/database-fixtures.ts` 以 `ipx` 超级用户按 tenant_id 显式
  播种，`cleanupTenant` 先删会话（级联清理业务数据）再尝试删租户。
  若租户被身份/审计外键阻止，则保留空租户，不回滚业务数据清理。

## 迁移清单

本轮新增：`deployments/postgres/migrations/V115__human_review.sql`

- `change_review_review_assignments`（含部分唯一索引：同一 Decision 一个未终结任务）
- `change_review_human_decision_history`（版本链，`UNIQUE(tenant_id, assignment_id, new_version)`）
- `change_review_review_idempotency`（`UNIQUE(tenant_id, user_id, idempotency_key)`）
- `change_review_review_audit`（只追加）
- `ALTER TABLE change_review_human_decisions` 增加 `assignment_id / verdict /
  expected_version / request_id`（可空，兼容历史行）

全部增量，无 DROP/TRUNCATE；历史迁移未修改。

## 部署步骤

```bash
docker compose -f deployments/compose/compose.yaml --profile core up -d db-migrate
docker compose -f deployments/compose/compose.yaml --profile core up -d --build api
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18000/api/health
```

## 已知环境风险

1. **镜像重建的 pip 哈希不一致**：某些网络环境下 `pip install -r requirements.txt`
   会对某个间接依赖报 hash mismatch（索引元数据与实际文件不一致）。切换到可用
   镜像源（如 `--build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`）
   可绕过。与业务代码无关。
2. **schema 版本闸门**：`services/api/database.py` 的 `REQUIRED_SCHEMA_VERSION`
   必须与迁移目录一致；落后时 API 拒绝启动（这是刻意的保护）。
3. **备用归档**：`/tmp/ipx-before-b3-07.dump`（SHA256
   `fd70be87546011a9c78d083a6b169dbd6a7dccae9b2418f302d0677c28da5961`），
   副本位于 `~/ipx-backups/`。已在隔离库 `ipx_restore_drill` 完成恢复演练
   （116 张表、147 个租户），演练库已删除。
