# E2E-05b：人工审批与交付授权验收记录

> 环境：本地 Docker Compose（edge `:18000`、api、device-gateway、identity、postgres）。
> 数据库schema：`V136 -> V137`（`V137__delivery_authorization.sql`）。
> 输入：E2E-05a 的真实审查会话 `7d592051-fcb2-4114-bbab-be5d19555650`（Digest `ba9df600-3858-49ec-877c-01e1d84a67f3`，5 文件 / 9 Finding）。

## 1. 目标

在 05a「Decision 自动验证」之上补齐两段能力：

1. **人工审批可执行**：队列返回真实的审核任务与 `canSubmit`，人工裁决落库后
   立即重新执行确定性验证；冲突级 `NEEDS_HUMAN` 也有 HTTP 入口。
2. **交付授权可冻结**：新增确定性交付门禁，把阻断项、统计与指纹固化为快照；
   人工 APPROVE / WAIVE / REJECT 以追加式记录绑定该指纹，作为 05c 受控 Apply
   的唯一放行依据。

不新增/不改写 UI 页面，复用既有 Human Review、Validator 与审计通道。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `deployments/postgres/migrations/V137__delivery_authorization.sql` | 人工裁决补 `resolution_id`；新增追加式 `change_review_delivery_authorizations`（RLS + 幂等唯一键） |
| `services/change_review/delivery/{gate,service,repository,exceptions}.py` | 交付门禁评估、授权写入、历史查询、权限与错误映射 |
| `services/change_review/human_review/service.py` | 新增 `queue()`：真实 assignment、`canSubmit`、`canCreateAssignment` |
| `services/change_review/human_review/policies.py` | 抽出非抛出式 `can_review()`，队列与提交共用同一权限判断 |
| `services/change_review/conflict_resolution/human_review.py` | 复核包/人工动作按 session 限定；校验 Decision 属于冲突成员；写入 `resolution_id` |
| `services/change_review/analysis_batch.py` | `_auto_validate_decision_run` 改为公开 `auto_validate_decision_run`，供冲突人工入口复用 |
| `services/change_review/reviewer/{models,decision_persistence}.py` | 人工裁决携带 `resolution_id` |
| `services/api/routers/change_review_sessions.py` | 新增 6 个端点；`human-decisions` 改由服务层计算 |
| `services/api/change_review_contracts.py` | 队列、冲突复核包、交付门禁与授权契约 |
| `contracts/openapi/ipx-api-v1.json` / `ipx-api.d.ts` | 重新导出（393 paths） |

新增端点：

| 方法 | 路径 |
| --- | --- |
| GET | `/api/change-reviews/sessions/{sid}/conflict-resolutions` |
| GET | `/api/change-reviews/sessions/{sid}/conflict-resolutions/{rid}/human-review` |
| POST | `/api/change-reviews/sessions/{sid}/conflict-resolutions/{rid}/human-decisions` |
| GET | `/api/change-reviews/sessions/{sid}/delivery-gate` |
| GET | `/api/change-reviews/sessions/{sid}/delivery-gate/authorizations` |
| POST | `/api/change-reviews/sessions/{sid}/delivery-gate/authorizations` |

## 3. 交付门禁规则

门禁只读领域表，不调用 LLM，按固定顺序输出阻断项：

| code | 条件 | 可豁免 |
| --- | --- | --- |
| `SESSION_NOT_FINISHED` | 会话状态不是 `completed` / `partially_completed` | 否 |
| `NO_DECISIONS` | 存在 Finding 但没有任何 Decision（零 Finding 的干净审查不阻断，见 `g01-zero-finding-delivery.md`） | 否 |
| `AGENTS_FAILED` | 有 Agent `status='failed'` | 是 |
| `NEEDS_HUMAN_DECISIONS` | 最新有效结论仍为 `NEEDS_HUMAN` | 是 |
| `CONFLICTS_OPEN` | 冲突组状态不是 `resolved` | 是 |
| `CONFLICTS_NEEDS_HUMAN` | `NEEDS_HUMAN` 冲突裁决没有关联人工动作 | 是 |
| `VALIDATION_MISSING` | 已确认 Finding 没有验证运行 | 否 |
| `VALIDATION_FAILED` | 最新验证运行 `status='FAILED'` | 否 |
| `VALIDATION_NEEDS_HUMAN` | 最新验证结果 `NEEDS_HUMAN` | 否 |
| `BLOCKING_FINDINGS` | 已验证的 `CRITICAL` / `HIGH` 已确认问题 | 是 |
| `HUMAN_REVIEW_OPEN` | 存在 `PENDING` / `IN_REVIEW` / `NEEDS_CHANGES` 审核任务 | 否 |

语义：

- 「最新有效结论」= 每个 Finding 最新 Decision，叠加该 Decision 上最新人工动作；
- 验证结果按 Finding 取最新运行（跨该 Finding 的所有 Decision）；
- `APPROVE` 只在无阻断项时成立；`WAIVE` 必须逐项列出可豁免阻断项且理由 ≥ 10 字符；
- 授权记录绑定 `gate_fingerprint`。新增 Decision、验证、冲突或人工任务都会改变
  指纹，旧授权自动失效（`deliveryGranted=false`），必须重新确认；
- 权限：租户管理员或会话创建者；身份只来自认证上下文。

## 4. 真实验收

### 4.1 门禁初始状态

```json
{"ready": false, "fingerprint": "94a50cb33f0e3103d935770e93081baf7eb8f5ece825783ccd9629a7326a9faf",
 "summary": {"files": 5, "agents": 4, "findings": 9, "decisions": 9,
             "confirmed": 0, "validated": 0, "needsHuman": 0,
             "blockingFindings": 0, "advisoryFindings": 0},
 "blockers": [{"code": "AGENTS_FAILED", "waivable": true, "count": 2,
               "items": ["code", "security"]}],
 "allowedActions": ["WAIVE", "REJECT"]}
```

`code` / `security` 两个 Agent 在 05a 轮次因输出未通过结构解析失败，会话为
`partially_completed`；门禁把评审覆盖不完整作为可豁免阻断项。

### 4.2 人工审批（真实 Decision）

| 项 | 值 |
| --- | --- |
| 队列 | 9 条 `INSUFFICIENT_EVIDENCE`，`canSubmit=false` / `canCreateAssignment=true` |
| Decision | `7a811080-0b04-41ea-8149-ec0b4d4e14c5`（test 角色：审计/并发语义无测试） |
| Assignment | `14019f54-a6a5-4f06-8194-26df1ba71565`，`PENDING v1 -> APPROVED v2` |
| 人工裁决 | `f64b6219-f877-4fe2-8487-5a5914850d26`，`ACCEPT`，sequence 10 |
| 验证结果 | run `a8da5484-a6f2-4c0e-a8ac-23f143f4dbe3`，`REJECTED`（证据缺失） |
| 幂等重放 | 同 `Idempotency-Key` 返回 `replayed=true`，assignment 仍为 v2，未新增第二行 |
| 队列回读 | 该 Decision `canSubmit=false`，`humanDecisions=[ACCEPT]` |

关键结论：**人工 ACCEPT 不会把 Decision 改成 VALIDATED，也不能绕过 Validator**。
该 Finding 没有位置证据，Validator 仍按 `EVIDENCE_NOT_FOUND` 拒绝。Pending
assignment 在审批后关闭，`HUMAN_REVIEW_OPEN` 不会误报。

### 4.3 授权与自动失效

人工动作后门禁指纹变为
`70eb21e5ab6c7a9892229888275a5063893d1a4304ff2583a393234128dcfe93`
（`confirmed=1`，新增一条验证运行）。

| 请求 | 结果 |
| --- | --- |
| `APPROVE`（无 `expectedFingerprint`） | `409`，返回最新门禁与 `AGENTS_FAILED` |
| `WAIVE` + `waivedBlockers=["AGENTS_FAILED"]` + 指纹 | `200`，授权 `dbeb7a98-0f65-472a-9be6-8bc65d180ea0` |
| 同理由重放 | `reused=true`，返回同一授权 ID |
| 伪造 `expectedFingerprint` | `409` |
| 授权后 `GET delivery-gate` | `ready=false`，`deliveryGranted=true`，`allowedActions=["WAIVE","REJECT"]` |
| `GET .../authorizations` | `items=1`，`current=WAIVE` |

授权快照冻结了 `AGENTS_FAILED` 的两个角色与当时的门禁指纹；05c 只能用该授权
ID + 指纹执行 apply，不能把「曾经批准」当成永久通行证。

### 4.4 审计与数据库

`audit_logs`（同一租户）：

```
change_review.delivery_waive              change_review_delivery_authorization  dbeb7a98-...
change_review.human_verdict_submitted     change_review_review_assignment       14019f54-...
change_review.review_assignment_created   change_review_review_assignment       14019f54-...
```

数据库核对：

| 查询 | 观测 |
| --- | --- |
| `change_review_human_decisions` | 1 行；`assignment_id=14019f54-...`，`resolution_id=NULL`，`action=verdict=ACCEPT` |
| `change_review_delivery_authorizations` | 1 行；`action=WAIVE`，`waived_blockers=["AGENTS_FAILED"]` |
| `change_review_decisions`（该会话） | 仍为 9 行，`stage='VALIDATED'` 0 行 |
| `change_review_validation_runs` | 10 行（05a 的 9 条 + 人工审批触发 1 条），全部 `REJECTED` |

## 5. 与 05c 的契约

05c 的受控 Apply 只接受同时满足以下条件的授权：

1. `action ∈ {APPROVE, WAIVE}`；
2. `gate_fingerprint` 等于执行时重新评估的指纹（防止授权后状态漂移）；
3. `digest_id` 与待应用 Diff 的 digest 一致；
4. 若为 `WAIVE`，未修复的阻断项必须在 `waived_blockers` 内，且仍然存在于当前门禁。

不满足时返回 `409` 并要求重新走人工授权，而不是自动降级。

## 6. 已知边界

1. 本轮真实数据没有 `NEEDS_HUMAN` 冲突裁决（冲突组 0），冲突复核包 →
   人工动作 → 自动验证 → 门禁收敛由
   `test_conflict_human_review_packet_apply_and_validation` 覆盖；同一入口在真实
   会话上的行为与单条 Decision 审批一致。
2. `BLOCKING_FINDINGS` 只覆盖 `CRITICAL` / `HIGH`；`MEDIUM` / `LOW` 计入
   `advisoryFindings`，不阻断交付。
3. 交付范围仍是单仓库、单 Digest；跨仓库/多分支策略留给后续 E2E。
4. 授权权限为「租户管理员或会话创建者」，尚未引入四眼原则（审批人 ≠ 提交人）。

## 7. 回归

```bash
python3 -m pytest tests/change_review tests/test_change_review_*.py -q   # 225 passed
python3 -m pytest tests/test_schema_version.py tests/test_contracts.py -q # 3 + 7 passed
python3 scripts/export_openapi.py --check                                # up to date
npm run api:types:check                                                  # 生成类型一致
cd desktop && npm run typecheck                                          # tsc 通过
```

迁移完整性检查在提交前会因 V137 尚未纳入 Git 报一次预期失败，提交后通过。
