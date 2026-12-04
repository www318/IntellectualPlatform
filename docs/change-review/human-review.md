# Human Review

## 为什么不是 Feedback

`change_review_feedback` 是 Finding 级轻量反馈（accepted/rejected/corrected/
needs_review），没有审核人身份链、版本、并发保护与审计，**不能**当作人工裁决。
本模块是独立领域：`change_review_review_assignments` + `change_review_human_decisions`
+ `change_review_human_decision_history` + `change_review_review_audit`
+ `change_review_review_idempotency`。

## 流程

```
创建审核任务（POST /human-reviews）
   │  校验 Decision 属于 Tenant + Session
   │  同一 Decision 只允许一个未终结任务
   ▼
PENDING
   │
   ▼
审核人读取详情（决策 / Finding / 证据 / 冲突 / 历史 / 审计 / 验证）
   │
   ▼
提交裁决（verdict + reason + expectedVersion + Idempotency-Key）
   │  身份取自 token
   │  幂等查重 → 版本校验 → 状态机校验
   ▼
单事务写入：human_decision + history + audit + idempotency + version+1
   │
   ▼
仅 ACCEPT：独立事务触发 Validator → 返回 validation 结果
```

## 前端交互

`desktop/src/app/ChangeReviewHumanReviewPage.tsx`

- 队列支持状态筛选；可按 Decision ID 创建任务。
- 理由为空时前端拦截（服务端仍会复核）。
- 提交中禁用按钮；失败保留已输入理由。
- `409` 显示最新版本并提供「重新读取」，不丢弃用户输入。
- 展示服务端返回的人工裁决与验证结果，并明确写出
  「人工裁决不等于验证通过」；绝不把提交成功显示成 `VALIDATED`。
- 审计时间线来自 `change_review_review_audit`。

## 常见错误

| 现象 | 原因 | 处理 |
|---|---|---|
| 409 + `latest` | 其他审核人已推进版本 | 刷新详情后重新提交 |
| 422 | 任务已是 APPROVED/REJECTED/WITHDRAWN | 终结态不可再提交，可重新开审 |
| 403 | 任务指派给他人 | 由被指派人或管理员操作 |
| 409（无 latest） | 同一 Idempotency-Key 用于不同请求体 | 为新操作生成新 key |

## 验证结果解读

| validation.status | 含义 |
|---|---|
| `COMPLETED` + `result: VALIDATED` | Validator 通过，已追加 VALIDATED 决策行 |
| `COMPLETED` + `result: REJECTED/NEEDS_HUMAN` | Validator 给出其他结论，人工意见保留 |
| `SKIPPED` | 决策已是 VALIDATED |
| `FAILED` | 验证器异常；人工裁决仍成立，可稍后重试验证 |
| `NOT_TRIGGERED` | 非 ACCEPT |

## 测试

`tests/test_change_review_human_review_api.py`（11 项）覆盖：ACCEPT 不改编源决策、
REJECT 不触发验证、REQUEST_REVISION → 再提交的版本链、重复未终结任务、过期版本、
真实并发、幂等重放、指派/管理员、跨租户、非法词与空理由、列表筛选与撤销。

`e2e/tests/human-review.spec.ts` 覆盖 UI 提交、理由必填、幂等与跨租户。
