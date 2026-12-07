# E2E-07 HARNESS-06：Approval & Lifecycle

> 状态：已实现（写工具默认关闭，审批 + Files Scope + 审计闭环）
>
> 基线：HEAD `8f77040`，CI Run `47821657342`（12/12 success）
>
> 上游：[e2e-07-harness-05-tool-broker.md](./e2e-07-harness-05-tool-broker.md)

## 0. 06-00 只读审计结论

| 事实 | 结论 |
| --- | --- |
| 写工具名称 | 服务端只有 `workspace_write`（builtin，LOW）；不存在 `workspace_patch` |
| 设备侧写工具 | `local_write_file` / `local_apply_patch`（device），本阶段不开放 |
| 审批台账 | `tool_approvals` + `tool_executions`，已有 `snapshot_digest` 摘要 |
| 原生审批恢复 | 决策端点直接执行被卡步骤并 `record_completed_call`，再走 resume |
| 外部 Harness | `ipx-tool-proxy-v1` 请求在进程内阻塞等待 `tool_response`，不能安全重启重放 |
| 取消 | 取消接口会把 pending 审批置为 expired，并把 Run 置为 cancelled |
| Files Scope | `authorize()` 已有 read/write/delete 与 `allowed_paths` / `denied_paths` 语义 |

因此 HARNESS-06 复用原生台账，但对外部 Harness 采用"同进程暂停 + 等待门"
而不是"决策端点执行 + 重启 Harness"。

## 1. 目标与结论

HARNESS-06 把外部 Harness 的工具调用从"只读直通"推进到"写操作必须经人工
审批"，并保持单一权限系统：

```text
Harness --tool_request--> Broker --(写工具)--> HarnessApprovalGate
                                              |  tool_approvals (既有表)
                                              |  agent_runs: waiting_approval
                                              v
                                        人工批准 / 拒绝
                                              |
Harness <--tool_response-- Broker <--make_executor（带 approval grant）
```

本阶段开放的工具：

- 写：`workspace_write`（LOW risk，builtin，写入 Agent 自己的 Workspace）
- 读：`workspace_read`、`workspace_list`、`knowledge_search`

`knowledge_search` 的知识库由服务端从本次 Run 的 `kb_id` 注入，Harness 只能
查询该知识库，不能自带或切换 `knowledge_base_id`。

不开放 Shell、MCP、Browser、A2A，也不开放设备侧 `local_write_file` /
`local_apply_patch`。`controlled_tool_execution` 仍为 **false**。

## 2. 审批绑定（06-01）

`tool_approvals` / `tool_executions` 是唯一审批台账，不新增表、不新建权限系统。

一次 Harness 写请求的绑定关系：

| 维度 | 存储位置 |
| --- | --- |
| Run | `tool_executions.run_id` |
| 步骤 | `tool_executions.step_id = harness:<sha256(run_id, request_id)>` |
| 工具 | `tool_executions.tool_id / tool_name` |
| 参数快照 | `tool_approvals.arguments_sha256`（`snapshot_digest`） |
| 请求指纹 | `step_id` 中的 `request_id` 哈希 |

`step_id` 由服务端生成，`ipx-tool-proxy-v1` 在契约层拒绝 Harness 携带身份
字段，因此无法伪造。执行前 `verify_approval_grant` 会再次比对：

1. 审批状态必须是 `approved`；
2. Run、step、tool、tool id 必须完全一致；
3. 实际执行参数重新计算的 `snapshot_digest` 必须等于审批快照。

任一项不一致 → 不执行，审批等待以 `tool_proxy.approval_binding_mismatch`
结束。

## 3. Run 暂停与恢复（06-02 / 06-03）

外部 Harness 在 `tool_request` 上阻塞等待 `tool_response`，因此暂停发生在
同一个 Run 内，不重启进程、不重放历史：

1. Broker 生成审批单并写入 `tool_approvals`；
2. `agent_runs.status` 由 `running` 条件更新为 `waiting_approval`；
3. 等待门轮询审批状态（默认 `IPX_HARNESS_APPROVAL_WAIT_SECONDS=240`）；
4. 人工在既有审批入口批准 / 拒绝；
5. 决策端点只写审批状态，不执行工具、不调用 resume worker；
6. 等待门观察到 `approved` 后再次校验绑定，将 Run 恢复为 `running`，
   然后才通过 `make_executor` 执行；
7. 执行结果写回审批的 `tool_executions` 行与 durable 账本。

决策端点对 `harness:` 步骤走独立分支，避免与原生审批的"决策端点直接执行"
路径冲突。

## 4. 写工具授权顺序（06-04）

Broker 对 `workspace_write` 的检查顺序：

1. 只读运行（`permission_mode=read_only`）→ `tool_proxy.policy_denied`
2. 绑定 Worktree 的 Run → `tool_proxy.files_scope_denied`
   （内置写工具无法证明效果落在 Worktree 内，不把风险转嫁给审批人）
3. Files Scope 存在时，按 `write` 权限与 `allowed_paths` / `denied_paths`
   校验 `path`；越权直接在审批前拒绝
4. Agent 绑定、LOW risk、`builtin` transport、参数 schema
5. 写工具**始终**要求人工审批，不因 `permission_mode=auto` 或绑定未声明
   `requires_approval` 而自动放行

读工具仍按 HARNESS-05 白名单；若租户显式绑定 `requires_approval=true`，
也会进入同一条审批等待门。`knowledge_search` 属于读工具，另外增加两道约束：

1. Run 必须绑定知识库；未绑定直接 `tool_proxy.tool_not_found`；
2. 请求中的 `knowledge_base_id` 与 Run 绑定不一致时 `tool_proxy.policy_denied`，
   缺失时由 Broker 注入服务端绑定值，再交给 schema 校验与执行器。

## 5. 取消、超时与恢复（06-05）

- **取消竞态**：取消接口先把 Run 置为 `cancelled` 并过期 pending 审批；等待门
  每轮先检查 Run 状态，再检查审批状态，取消优先。批准后、执行前还会再次
  条件更新 `waiting_approval → running`；若失败则不执行。
- **超时**：等待门到期时条件 `pending → expired`，Run 恢复 `running`，返回
  `tool_proxy.approval_timeout`；不会自动重试。
- **中断**：等待协程被取消（客户端断开、服务关闭、Harness 总超时）时，
  过期 pending 审批、把已批准但未执行的 execution 行标记 failed，并避免
  Run 永久停在 `waiting_approval`。
- **终态保护**：外部 Run 的完成 / 失败写入使用
  `WHERE status NOT IN ('cancelled','failed')`，迟到的协议错误不能把已取消的
  Run 改回 completed。
- **已知边界**：若 API 进程在审批等待期间崩溃且部署没有 Temporal，Run 会停留
  在 `waiting_approval`；管理员可用取消接口收尾，审批本身 10 分钟后过期。
  跨进程自动恢复不在本阶段范围。审批等待（默认 240s）也必须短于 Harness
  的 `timeout_seconds`，否则 Harness 总超时会先终止 Run。

## 6. Exactly-once 与不确定结果（06-06）

- 审批消费是条件更新：`pending → approved/rejected` 只有一次成功。
- 写调用使用稳定的 `step_id`，durable 账本对同一 `(run, step)` 只允许一次
  实际执行；已 `SUCCEEDED` 的调用直接回放结果。
- 同一 `request_id` 重复到达 → `tool_proxy.duplicate_request`，不会二次审批。
- 执行中断 / 超时 → durable 标记 `UNCERTAIN`，Broker 返回
  `tool_proxy.uncertain` 且 `retryable=false`；不会自动重试。
- 消息幂等不等于外部写入幂等：因此批准后才执行、执行结果落账，且不在
  审批端点重复执行。

## 7. 已明确不做的边界

- 不开放 `local_apply_patch` / `local_write_file` / Shell / MCP / Browser / A2A；
- 不为 Worktree 场景提供内置写工具；该场景需要独立的 Worktree 文件适配器；
- 不做自动审批、自动重试或"审批后批量放行后续步骤"；
- 不改变原有原生审批语义（非 `harness:` 步骤仍走原路径）；
- `knowledge_search` 已通过本阶段接入 Broker，但仍只读且受 Run 知识库绑定约束。

## 8. 验证

新增测试：

- `tests/test_harness_approval.py`：审批绑定、Run 暂停/恢复、拒绝、超时、
  取消竞态、摘要篡改、跨 Run/步骤/参数复用、决策端点只记录不执行、
  durable 账本重复执行保护。
- `tests/test_harness_tool_broker.py`：写工具白名单、无审批门拒绝、批准后执行、
  拒绝/取消不执行、只读模式、Worktree 绑定、Files Scope 越权、重复请求；
  `knowledge_search` 的知识库注入、切换拒绝与未绑定拒绝。

本地执行：

```bash
IPX_TEST_DATABASE_URL='postgresql://ipx:change-this-local-password@127.0.0.1:55432/ipx_test' \
  /tmp/ipx312/bin/python -m pytest \
  tests/test_harness_approval.py tests/test_harness_tool_broker.py \
  tests/test_external_harness.py tests/test_tool_proxy_protocol.py \
  tests/test_agent_approval_handoff.py tests/test_approval_resume.py -q
```

## 9. 运营开关

| 环境变量 | 默认 | 作用 |
| --- | --- | --- |
| `IPX_ENABLE_HARNESS_TOOL_BROKER` | 关闭 | 总开关；关闭时所有请求 denied |
| `IPX_DISABLE_HARNESS_TOOL_PROXY` | 未开启 | 全局 kill switch |
| `IPX_HARNESS_APPROVAL_WAIT_SECONDS` | 240 | 单次审批等待上限（5–540） |

生产默认保持关闭；开启前需确认隔离能力探测通过、租户有第二名管理员可审批。
