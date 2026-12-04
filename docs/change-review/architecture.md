# IPX Change Review 架构

## 分层与职责

```
Desktop (React 19 + Tauri 2, src/app)
  Dashboard · Session Explorer/Detail · Decision Explorer/Detail
  Conflict Workspace · Human Review · Reviewer Trace · Diff Viewer
        │  统一 client（packages/ui-contract/transport/http.ts）
        │  Bearer 注入 / 401 单次刷新 / ApiError
        ▼
API 层 (services/api/routers/change_review_sessions.py)
  Decision · Conflict · Human Review · Digest · Diff
        │
        ▼
领域服务 (services/change_review/*)
  reviewer/         Reviewer 裁决持久化
  conflict/         冲突分组与成员
  conflict_resolution/  确定性 Resolver 产物持久化
  conflict_arbiter.py   人工冲突裁决（唯一 UPDATE conflict_groups 路径）
  validator/        确定性验证（含人工裁决核验）
  human_review/     人工审核任务、裁决版本、幂等、审计
        │
        ▼
PostgreSQL（RLS 强制租户隔离）
```

## 四条不可跨越的边界

1. **前端不做业务判断。** 阶段、裁决、验证结果、冲突结论全部来自服务端；
   前端只负责展示与发起操作。
2. **人工裁决不改 DecisionStage。** Human Review 有独立状态机；`ACCEPT`
   只是审核意见，是否 `VALIDATED` 由 Validator 决定。
3. **证据必须来自持久化表。** `change_review_decision_evidence` 是
   `decision_detail.evidence` 的唯一来源，不从文本推断。
4. **Resolver 产物与人工冲突裁决分表，互不覆盖。** Resolver 只写
   `change_review_conflict_resolutions`；人工裁决只追加
   `change_review_conflict_arbitrations` 并推进 `conflict_groups` 状态，
   不得改写 Resolver 历史，也不得改写 Reviewer 的 PROPOSED 决策行。

## 请求链路（写操作）

```
POST .../human-reviews/{id}/decisions
  → 认证（JWT，身份仅取自 token）
  → Tenant / Session / Assignment / Decision 逐级归属校验
  → Idempotency-Key 查重（同 key 同请求 → 返回原响应）
  → 乐观锁 version 校验（失败 409 + latest）
  → 状态机校验（PENDING/IN_REVIEW/NEEDS_CHANGES 可提交）
  → 单事务：human_decision + history + audit + idempotency + assignment.version+1
  → commit
  → （仅 ACCEPT）独立事务调用正式 Validator；失败不回滚人工裁决
```

## 为什么 Validation 在提交之后

Validator 内部自行提交事务并可能写 VALIDATED 决策行。若与人工裁决同事务，
验证器故障会把已经成立的审核意见一起回滚；若在提交前调用，则会产生无法
回滚的外部副作用。当前顺序保证：**人工裁决先成立，验证结果单独可追溯**。

## 目录

```
services/change_review/human_review/
  models.py       状态与裁决词表
  transitions.py  状态迁移校验
  policies.py     审核授权（指派/管理员）
  repository.py   全部 SQL（含批量查询）
  idempotency.py  请求哈希与重放
  service.py      编排 + 验证触发
services/change_review/conflict_arbiter.py  人工冲突裁决（追加式 + 乐观锁）
services/api/routers/change_review_sessions.py   HTTP 契约
deployments/postgres/migrations/V115__human_review.sql
deployments/postgres/migrations/V127__change_review_conflict_arbiter.sql
```

`conflict_arbiter.py` 的幂等走服务端 `request_hash`，与 `human_review/idempotency.py`
的 `Idempotency-Key` 头方案是两套独立机制，不共用。

## 前端结构

```
desktop/src/app/
  change-reviews-api.ts          类型 + 全部读写服务函数
  hooks/useChangeReviews.ts      useState/useEffect + requestId 守卫（项目约定）
  ChangeReview*Page.tsx          9 个视图
  router.ts / dispatch.ts        自研 hash 路由（view + 单 id）
```

`style-guard.test.ts` 锁死样式纪律：`src/app` 下只允许 `mount.css`，新增 UI
必须复用既有类名（`panel`、`ep-*`、`trow`、`chip`、`btn`、`empty`）。
