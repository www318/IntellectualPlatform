# 安全模型

## 身份与租户

- 身份只来自 JWT（`sub` = user_id，`tenant_id`），由 `current_user` 依赖解析。
- 请求体**不接受**操作人 ID；`actorUserId` 永远取自 token。
- 无 `X-Tenant` 头：租户上下文不可由客户端指定。
- 连接层同时设置 `app.tenant_id`，所有新表启用 `FORCE ROW LEVEL SECURITY`。

## 逐级归属校验

```
Tenant(token) → Session → Decision Run → Decision → Evidence
                          ↘ Conflict → Conflict Member → Finding
                                        ↘ Conflict Arbitration
                          ↘ Review Assignment → Human Decision
```

任一层不匹配一律返回 `404`，不区分「不存在」与「不属于你」，避免探测
其他租户的 ID 是否存在。

人工冲突裁决的归属校验为 `Tenant → Session → ConflictGroup` 三级
（`_group_row` 同时按 `tenant_id`、`session_id`、`id` 过滤），裁决行的
`actor_user_id` 只取自 token 的 `sub`，请求体不接受操作人 ID。

验证覆盖（`tests/test_change_review_*_api.py`）：

- 伪造 Session ID / Run ID / Decision ID / Conflict ID / Assignment ID → 404
- 他租户 token 访问 → 404
- 未认证 → 401
- 跨会话 Finding 出现在冲突成员中 → 只返回 ID，`finding: null`

## 权限

- 审核任务未指派：本租户任意成员可提交。
- 已指派：仅被指派人与租户管理员可提交，其余 403。
- 管理员判定走数据库 `user_roles`，不信任 token 里的 `roles` 声明。

## 写入约束

- `ipx_app` 对 `change_review_review_audit`、`change_review_human_decision_history`、
  `change_review_review_idempotency` 只有 `SELECT, INSERT`：审计不可改写。
- 人工裁决不写入 `change_review_decisions`，只写 `change_review_human_decisions`。
- `ipx_app` 对 `change_review_conflict_arbitrations` 只有 `SELECT, INSERT`：
  人工冲突裁决 append-only，不可改写或删除。
- 人工冲突裁决不写 `change_review_conflict_resolutions`，Resolver 产物不被覆盖。
- Validator 的 `HUMAN_AUTHORITY` 检查识别 `ACCEPT` / `REQUEST_REVISION`，
  非法动作直接 `FAIL`（`HUMAN_AUTHORITY_MISSING`）。
- 前端不承担权限判断；页面禁用只是体验，服务端始终复核。

## 幂等与并发

- `Idempotency-Key` 唯一约束 `(tenant_id, user_id, key)`；同 key 不同请求体 409。
- `assignment.version` 条件更新，杜绝「两个审核人同时成功」。
- 并发测试：两个线程同时提交，恰好一个成功、一个 `VersionConflict`，
  且 `human_decisions` 只有一条。
- 人工冲突裁决走**另一套**幂等：服务端按请求体算 `request_hash`，
  `UNIQUE (tenant_id, request_hash)` 去重，不读 `Idempotency-Key` 头；
  乐观锁在 `conflict_groups.version`，输家拿 `409` + 最新冲突组快照。

## 传输与浏览器

- CORS 白名单为精确来源 + 可选正则；`allow_credentials=True` 时不使用 `*`。
- 允许的请求头包含 `Idempotency-Key`、`X-Request-Id`。缺失这两个头会让
  preflight 失败，前端只能看到「无法连接服务」——E2E 已覆盖该回归。

## 敏感数据

- 不返回 Reviewer 原始响应。
- 审计只记录动作、状态迁移、版本、请求 ID 与理由长度，不记录 token/密码。
- 理由长度上限 2000，落库前 `strip()`。
