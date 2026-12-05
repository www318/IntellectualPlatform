# E2E-05c：受控 Worktree Apply 验收记录

> 环境：本地 Docker Compose（edge `:18000`、api、device-gateway、identity、postgres）。
> 数据库 schema：`V137 -> V138`（`V138__delivery_apply.sql`）。
> 输入：E2E-05b 已放行的会话 `7d592051-fcb2-4114-bbab-be5d19555650`（Digest `ba9df600-3858-49ec-877c-01e1d84a67f3`，5 文件 / 9 Finding）。

## 1. 目标

在 05b「人工授权」之上补齐第三段能力：**把授权的 Diff 受控写入设备本地 Worktree**。

* 授权是唯一放行依据：执行时重新评估门禁、比对指纹、确认授权未被替换；
* 先计划、再写入：计划用设备只读工具探测目标文件，服务端模拟 hunk 匹配，
  给出 before/after SHA-256 与冲突清单；写入时把 before SHA-256 作为
  `expected_sha256`，文件在计划之后被改动会直接拒绝；
* 追加式 Apply 记录：每次真正尝试都新增一行，逐文件记录结果、备份凭证与
  失败原因；中断的 `applying` 记录超时自动标记为 `failed`，允许重试接管；
* 不执行 git commit / CI，也不修改任何审查决策。

不新增 UI 页面，复用既有 Human Review、交付门禁、Worktree 与 Device Gateway。

## 2. 实现

| 位置 | 变更 |
| --- | --- |
| `deployments/postgres/migrations/V138__delivery_apply.sql` | 新增 `change_review_delivery_applies`（追加式、幂等、RLS）与 `change_review_delivery_apply_files`（逐文件结果） |
| `services/change_review/delivery/apply.py` | 计划生成、授权校验、门禁复核、设备逐文件写入、失败留痕 |
| `services/change_review/delivery/repository.py` | Apply 记录的插入、状态迁移、历史查询、`already_applied` 识别 |
| `services/change_review/delivery/exceptions.py` | 新增 `AuthorizationNotFound` / `AuthorizationSuperseded` / `ApplyTargetInvalid` / `ApplyPlanConflict` / `ApplyPlanChanged` / `ApplyInProgress` / `ApplyFailed` |
| `services/api/change_review_contracts.py` | `DeliveryApplyPlan` / `DeliveryApplyRecord` / `DeliveryApplyRequest` / `DeliveryApplyResponse` / `DeliveryApplyHistory` |
| `services/api/routers/change_review_sessions.py` | 新增 3 个端点：`POST .../delivery-apply/plan`、`GET .../delivery-apply`、`POST .../delivery-apply` |
| `services/api/database.py` | `REQUIRED_SCHEMA_VERSION` 137 → 138 |
| `contracts/openapi/ipx-api-v1.json` / `ipx-api.d.ts` | 重新导出（395 paths） |

新增端点：

| 方法 | 路径 |
| --- | --- |
| POST | `/api/change-reviews/sessions/{sid}/delivery-apply/plan` |
| GET | `/api/change-reviews/sessions/{sid}/delivery-apply` |
| POST | `/api/change-reviews/sessions/{sid}/delivery-apply` |

## 3. 执行契约

执行 `POST .../delivery-apply` 必须同时满足：

1. `authorizationId` 是该会话**最新一条**授权记录（REJECT / 新 APPROVE 都会让旧记录失效）；
2. `action ∈ {APPROVE, WAIVE}`；
3. 重新评估的 `gate_fingerprint` 与授权时完全一致（授权后任何审查状态变化都会让指纹漂移）；
4. `digest_id` 与会话当前 Digest 一致；
5. `planHash` 等于重新生成的计划指纹（计划之后任何 Worktree 文件变化都会改变计划）；
6. 计划中所有文件 `state=ready`，没有冲突。

不满足时返回 409，并在 `detail.latest` 里携带最新门禁或计划，要求重新走人工授权或重新生成计划。

## 4. 真实计划与冲突检测

计划阶段用设备只读工具 `local_read_file` 探测目标文件，服务端按设备端
`local_apply_patch` 的语义模拟 hunk 匹配，输出：

* `beforeSha256`：目标文件当前内容哈希；
* `afterSha256`：hunk 应用成功后的内容哈希；
* `state`：`ready` / `already_applied` / `conflict`；
* `conflictCode`：`OUT_OF_SCOPE` / `MISSING_FILE` / `FILE_EXISTS` / `HUNK_MISMATCH` /
  `AMBIGUOUS_CONTEXT` / `DIFF_INCOMPLETE` / `DEVICE_ERROR` / `UNSUPPORTED_CHANGE` 等。

`already_applied` 识别：如果上一次 Apply 已写入该文件，且目标内容与
`afterSha256` 一致，则标记为 `already_applied`，不重复调用设备写入。

## 5. 写入与失败留痕

逐文件写入：

* 修改文件：调用设备 `local_apply_patch`，传入 `expected_sha256=beforeSha256`；
  设备在计划之后被改动时拒绝覆盖；
* 新增文件：调用设备 `local_write_file`；
* 每写一个文件就插入一行 `change_review_delivery_apply_files`，记录
  `status=applied/already_applied/failed`、before/after 哈希、设备返回的备份路径；
* 任何一个文件失败后，后续文件标记为 `failed`（`error=未执行：前序文件 Apply 失败`），
  避免半成品落盘后无法定位；
* Apply 记录最终状态：`applied`（全部成功）/ `partial`（部分成功）/ `failed`（全部失败）。

## 6. 幂等与中断恢复

* 同一 `(tenant, session, authorization, worktree, planHash, actor)` 生成
  `request_hash`，重复提交返回 `reused=true`，不新增行；
* 超过 15 分钟仍停留在 `applying` 的记录视为进程中断，自动迁移为 `failed`，
  允许新的尝试接管；
* 历史记录全部保留，用于审计与失败恢复；不提供「回滚」端点——设备侧的
  backup 文件路径已在 `change_review_delivery_apply_files.backup` 中留痕。

## 7. 与 05d 的边界

05c 只负责「把 Diff 写到 Worktree」。以下动作留给 05d：

* `git add` / `git commit` / `git push`；
* 触发 CI；
* Merge / PR 创建；
* Worktree cleanup（删除分支与工作目录）。

## 8. 真实设备验收

设备：`27cacd73-abe6-4cd1-adef-2b104aa1c73d`（macOS，workspace 为本仓库），
运行时 `ipx-local-runtime` 通过 `wss://edge/device/ws` 上线并声明
`local_read_file` / `local_apply_patch` / `local_write_file`。

专用 Worktree：

| 项 | 值 |
| --- | --- |
| Worktree ID | `05c00000-0000-4000-8000-000000000001` |
| 分支 | `ipx/e2e-05c-apply` |
| 路径 | `IntellectualPlatform-ipx-05c-apply`（与主仓库同一 Git common dir） |
| files_scope | `services/**`、`tests/**`，读写允许，删除禁止 |

### 8.1 新建真实会话的端到端链路

05a 原始 Digest 的 4 个文件改动已经合入当前 HEAD，直接对 HEAD 生成计划会得到
`HUNK_MISMATCH`。因此先用 `git apply --reverse` 在专用 Worktree 重建 05a 之前的
基线并提交，把 `base_commit` 同步为该提交（设备每次调用都会校验分支与 HEAD）。

另外用真实 HTTP 创建了一个只含单文件完整 diff 的新 Digest
`b18e4b23-a9dc-49b7-a0f5-9f84c7f28e3d` 与会话
`f5454751-5a2d-4416-885d-336589dd54cf`；按用户确认，通过服务层写入一条确定性
`REJECTED` Decision（不调用模型）使门禁 ready：

```text
fingerprint 257068bd8bb7f83fab718cf4437252528e036b185e333952f95a120cefc45d4a
APPROVE 授权 bb035e31-01d8-45b1-b9fd-894d165e1af1
```

计划结果（真实设备读取 + 服务端 hunk 匹配）：

```json
{"ready": true, "summary": {"files": 1, "ready": 1, "conflicts": 0, "additions": 2},
 "planHash": "ba247e5e486d6d83015d10918b454b7024f53764715785c65ca902ab385710cc"}
```

执行结果：

```text
Apply d929bb1c-5f10-4aba-9eb0-e716beefdc92  status=applied  applied=1 failed=0
backup=1796494732640-exceptions.py.bak
重放：reused=true，返回同一 apply id，未新增记录
磁盘 sha256 = 426b452099bdb18690d9d4aeff96cb763d69eb783d0dc67f40e304760b49e733
             == 计划 afterSha256
```

### 8.2 05a 原始 5 文件 + 05b WAIVE 授权

在重建的旧基线上对会话 `7d592051-...` 生成计划，5 个文件全部 `ready`，
`planHash=fd854f80...53d66f`。直接使用 05b 的 WAIVE 授权
`dbeb7a98-0f65-472a-9be6-8bc65d180ea0`（`AGENTS_FAILED` 豁免）执行：

```text
Apply e9739796-3695-4058-868f-6924f0e6fd53  status=applied  file_count=5 applied=5 failed=0
team.py            backup=1796494890551-team.py.bak
tool_policy.py     backup=1796494890637-tool_policy.py.bak
project_context.py backup=1796494890722-project_context.py.bak
agent.py           backup=1796494890830-agent.py.bak
test_agent_tool_pool.py backup=1796494890924-test_agent_tool_pool.py.bak
重放：reused=true
```

`git diff --stat` 为 `5 files changed, 65 insertions(+), 7 deletions(-)`，与 Digest
统计完全一致；5 个文件逐一通过 `git apply --check --reverse`，说明落盘内容与目标
补丁一致，实际 SHA-256 均等于计划中的 `afterSha256`。

### 8.3 安全边界实测

| 场景 | 观测 |
| --- | --- |
| 授权后追加一条 Decision | 指纹变化，`deliveryGranted=false`；旧授权执行返回 `409 门禁状态在授权后发生变化` |
| Apply 成功后重新生成计划 | 文件状态为 `already_applied`，不会重复写入 |
| 收紧 task `files_scope` 为 `docs/**` | 5 个文件全部 `OUT_OF_SCOPE`，`ready=false`，不调用写入 |
| scope 决策审计 | `file_scope_audit` 中该 Worktree 有 6 条 `delivery_apply / allow`（5 个目标文件 + 1 次单文件验收） |
| 审计日志 | `change_review.delivery_apply_executed` 已落 `audit_logs` |
| 数据库 | `change_review_delivery_applies` 2 行均 `applied`；`..._apply_files` 逐文件记录 before/after/backup |

> 验收用的 Worktree、分支与两处确定性 fixture 会话保留在本地，作为 05d
> Commit/CI 的输入；不会提交到当前开发分支。

## 9. 回归

```bash
python3 -m pytest tests/change_review tests/test_change_review_*.py -q   # 236 passed
python3 -m pytest tests/test_schema_version.py tests/test_contracts.py -q # 10 passed
python3 scripts/export_openapi.py --check                                # up to date
npm run api:types:check                                                  # 生成类型一致
cd desktop && npm run typecheck                                          # tsc 通过
```

迁移完整性检查在提交前会因 V138 尚未纳入 Git 报一次预期失败，提交后通过。
