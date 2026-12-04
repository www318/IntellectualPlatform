# API 契约

所有端点位于 `/api/change-reviews`，凭证为 `Authorization: Bearer <JWT>`；
租户由 token 内的 `tenant_id` 决定，**没有**可覆盖的租户请求头。

## 读

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/digest` | 租户级聚合（会话/决策/Finding/冲突/需人工） |
| GET | `/digests` | 最近 30 条变更快照 |
| GET | `/digests/{did}` | 快照详情 + 单批审阅记录 + 覆盖率 |
| GET | `/sessions` | 最近 30 条会话（无分页参数） |
| GET | `/sessions/{sid}` | 会话详情 |
| GET | `/sessions/{sid}/agents` | Reviewer 执行 |
| GET | `/sessions/{sid}/findings` | Finding 列表 |
| GET | `/sessions/{sid}/conflicts` | 冲突分组（可选 `status` / `limit` / `offset`），含 `version` |
| GET | `/sessions/{sid}/conflicts/{cid}` | 冲突详情（成员 Finding/Decision/Evidence + 裁决历史） |
| GET | `/sessions/{sid}/conflicts/{cid}/arbitrations` | 人工冲突裁决历史（追加式，按时间升序） |
| GET | `/sessions/{sid}/diff` | 冻结 digest 中的 unified diff |
| GET | `/sessions/{sid}/decision-runs` | Decision Run 列表 |
| GET | `/sessions/{sid}/decision-runs/{rid}/decisions` | 决策列表（按 `sequence` 升序） |
| GET | `/sessions/{sid}/decisions/{did}` | 决策详情 |
| GET | `/sessions/{sid}/human-reviews` | 审核队列（`status`/`decisionId`/`assignedUser`/`limit`/`offset`） |
| GET | `/sessions/{sid}/human-reviews/{hid}` | 审核详情（决策/Finding/证据/冲突/历史/审计/验证） |
| GET | `/sessions/{sid}/human-reviews/{hid}/history` | 裁决版本链 + 审计 |
| GET | `/sessions/{sid}/report` | 会话摘要报告（既有契约） |
| GET | `/sessions/{sid}/review-report` | 完整审查报告（见「完整审查报告」） |
| GET | `/sessions/{sid}/events` | 会话事件流（SSE，按 `after` 断点续传） |

## 写

| 方法 | 路径 | 头 | 说明 |
|---|---|---|---|
| POST | `/digests` | — | 创建变更快照（服务端再做一次凭据脱敏） |
| POST | `/sessions` | `Idempotency-Key` | 创建会话；`deferExecution=true` 只冻结输入不执行 |
| POST | `/sessions/{sid}/start` | — | 启动已 `prepared` 的会话（原子认领，重复调用幂等） |
| POST | `/sessions/{sid}/decision-runs` | — | 创建（或复用）Analysis Batch：冻结 Reviewer 输入上下文 |
| POST | `/sessions/{sid}/decision-runs/{rid}/execute` | — | 执行（或恢复）Reviewer 调用；同键成功执行直接复用 |
| POST | `/sessions/{sid}/decision-runs/{rid}/conflict-resolutions` | — | 对该批次全部冲突组执行确定性裁决（追加式、幂等） |
| POST | `/sessions/{sid}/human-reviews` | — | 创建审核任务；同一 Decision 已有未终结任务返回 `409` |
| POST | `/sessions/{sid}/human-reviews/{hid}/decisions` | `Idempotency-Key` | 提交裁决；版本过期 `409` |
| POST | `/sessions/{sid}/human-reviews/{hid}/withdraw` | — | 撤销任务（`expectedVersion`） |
| POST | `/sessions/{sid}/conflicts/{cid}/arbitrations` | — | 人工冲突裁决；版本过期 `409` |
| POST | `/sessions/{sid}/findings/{fid}/feedback` | — | Finding 级轻量反馈（**不是**人工裁决） |
| PATCH | `/sessions/{sid}/findings/{fid}` | — | 带乐观锁的 Finding 修正（追加版本，不覆盖原始输出） |

## 发起审查

```
POST /digests                       # 冻结本轮输入（分支 / 签名 / 文件 / 批次）
POST /sessions {deferExecution}     # 登记会话与 Agent，立即返回 session id
GET  /sessions/{sid}/events         # 立刻可订阅（按 after 续传）
POST /sessions/{sid}/start          # prepared -> running 原子认领
```

幂等：
- `POST /sessions` 的 `Idempotency-Key` 落 `change_review_sessions.idempotency_key`
  （`UNIQUE (tenant_id, idempotency_key)`）：重复点击或网络重试复用同一个会话；
- `POST /sessions/{sid}/start` 用条件更新认领，并发/重复启动只有一个生效，
  输家返回 `started: false` + `reused: true`，不会产生第二个批次；
- 执行失败时会话收敛为 `failed` 并写入 `summary.error`，重试以同一 Digest 重新发起。

## Analysis Batch（Reviewer 决策批次）

多 Agent 审查只产出 Finding 与冲突分组；Decision 必须经过 Reviewer 管线：

```
POST /sessions/{sid}/decision-runs
  -> { decisionRunId, created, contextFingerprint, inputFingerprint,
       configurationHash, promptVersion, findings, conflicts,
       omittedFindings, estimatedTokens, budgetLimitTokens }

POST /sessions/{sid}/decision-runs/{rid}/execute
  -> { status, reused, recovered?, executionId?, decisionIds?, error?, decisions[] }

POST /sessions/{sid}/decision-runs/{rid}/conflict-resolutions
  -> { resolutions[], needsHuman, reused }
```

幂等键 = 冻结输入指纹（不含 run id）+ 配置指纹（模型 / Prompt 版本 / 预算）：
同一输入重复创建复用同一个 Decision Run，快照不可变；`execute` 由
`request_hash` 保证同键成功执行不重复调模型、不重复计费，`RESPONDED` 走恢复路径。

## 完整审查报告

`GET /sessions/{sid}/review-report` 分区：
`session` · `digest`（分支 / 签名 / 文件数 / 批次）· `agents` · `findings` ·
`decisionRuns` · `decisions` · `evidence` · `conflicts`（含人工裁决）·
`humanReview`（任务 + 裁决）· `validations` · `reviewerExecutions` ·
`cost` · `timeline`（root run 事件）· `unresolved`（未解决问题清单）。
全部字段来自服务端事实，前端只做序列化导出（Markdown / JSON）。

## 事件流

`GET /sessions/{sid}/events?after=<sequence>&timeout=<秒>`：

- `event:` 是 `run_events.event_type`（`execution.run.started`、
  `execution.team.task.started|succeeded|failed`、`execution.step.*`、
  `execution.usage.reported`、`execution.run.succeeded|failed|cancelled`）；
- `data` 是 `{sequence, type, payload, createdAt}`；
- 收到终态事件即收尾；超时发 `event: timeout` 并带 `after`，客户端据此续传；
- 客户端按 `sequence` 去重，重连时把 `after` 设为已收到的最大 sequence。

提交体：

```json
{ "verdict": "ACCEPT", "reason": "Reviewed the supporting evidence.", "expectedVersion": 5 }
```

响应：

```json
{
  "assignment": { "id": "...", "status": "APPROVED", "version": 6 },
  "humanDecision": { "id": "...", "verdict": "ACCEPT", "actorUserId": "..." },
  "history": [{ "previousVersion": 5, "newVersion": 6, "newVerdict": "ACCEPT" }],
  "validation": { "status": "COMPLETED", "result": "VALIDATED", "validatedDecisionId": "..." },
  "replayed": false
}
```

`validation.status` 取值：`COMPLETED` / `SKIPPED`（已 VALIDATED）/
`FAILED`（验证器故障）/ `NOT_TRIGGERED`（非 ACCEPT）。

## 人工冲突裁决

`POST /sessions/{sid}/conflicts/{cid}/arbitrations` 是**独立于 Human Review 的
写入路径**，认证身份仅取自 token。

提交体：

```json
{ "action": "KEEP_MEMBER", "rationale": "成员 A 的证据更完整。",
  "expectedVersion": 3, "canonicalFindingId": "..." }
```

| 字段 | 约束 |
|---|---|
| `action` | `KEEP_MEMBER` / `KEEP_ALL` / `REJECT_ALL` / `ESCALATE` / `REOPEN` |
| `rationale` | 必填，1–2000 字符 |
| `expectedVersion` | ≥ 1，冲突组乐观锁 |
| `canonicalFindingId` | 仅 `KEEP_MEMBER` 可传，且必须是该组成员 Finding |

响应：

```json
{
  "id": "...", "sessionId": "...", "conflictGroupId": "...",
  "action": "KEEP_MEMBER", "status": "resolved",
  "previousVersion": 3, "newVersion": 4,
  "actorUserId": "...", "requestId": "...", "requestHash": "...",
  "createdAt": "...", "reused": false,
  "group": { "id": "...", "status": "resolved", "version": 4, "resolution": "KEEP_MEMBER" }
}
```

**幂等语义与 Human Review 不同**：本端点**不读 `Idempotency-Key` 头**，由服务端按请求体
计算 `request_hash` 去重。同一请求重放返回原裁决并置 `reused: true`（此时响应不含
`group`，也不写审计）；并发同 hash 插入撞唯一约束时回滚到 savepoint 并转为复用。
因此客户端无需、也无法通过请求头控制幂等。

`group` 仅在 `reused: false` 时返回。

## 错误语义

| 状态 | 场景 |
|---|---|
| 400 | 非法裁决词、理由为空/超长；非法裁决动作、`KEEP_MEMBER` 未指定成员 Finding、非 `KEEP_MEMBER` 却传 `canonicalFindingId` |
| 401 | 缺少或无效 token |
| 403 | 任务已指派给其他用户且非管理员 |
| 404 | 租户/会话/冲突/审核任务/决策不存在或不属于当前上下文 |
| 409 | 版本过期（带 `latest`）、幂等键复用冲突、重复未终结任务；冲突组 `version` 过期 |
| 422 | 状态机不允许（如对 `APPROVED` 再次提交；已 `resolved` 冲突组执行非 `REOPEN` 动作；非 `resolved` 冲突组执行 `REOPEN`） |

`409` 版本冲突体：

```json
{ "detail": { "message": "审核任务版本已变化，请重新读取后再提交",
              "latest": { "id": "...", "status": "PENDING", "version": 6 } } }
```

## 契约样本

真实响应保存在 `contracts/`：

`decision-list` · `decision-detail` · `decision-run-list` · `conflict-list` ·
`conflict-detail` · `human-review-list` · `human-review-detail` ·
`human-review-submit.request` · `human-review-submit.response` · `digest`

前端 `change-reviews-contract.test.ts` 直接读取这些文件断言字段集合，
防止类型与后端漂移。

`arbitrations` 端点目前**没有**契约样本，其响应字段不受前端契约断言保护；
改动 `conflict_arbiter.py` 的输出结构时需同步本文档并补样本。

## 明确不返回

- Reviewer 的原始模型响应（`rawResponse` 从未出现在任何响应中）
- 跨会话 Finding 的内容（冲突详情只返回 ID 与 `finding: null`）
- 覆盖式状态修改接口（没有 `PUT stage`）
- Resolver 的原始裁决行：arbitrations 响应只含人工裁决与冲突组当前快照，
  Resolver 产物在 `change_review_conflict_resolutions`，经 conflict-detail 读取
