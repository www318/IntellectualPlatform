# E2E-04b-GUI-01 实机验收记录

- 验收日期：2026-12-06（Asia/Shanghai）
- 验收环境：本机 Docker Compose 栈（edge / gateway / api / device-gateway / identity / postgres）+ Pegasus Desktop debug 构建
- 验收对象：E2E-04b Desktop 多 Agent 开发编排
- 结论：**12 / 12 通过**。多 Agent 真实改代码、独立 Worktree、Files Scope、真实模型、Supervisor 指挥中心、SSE 断线重连、取消、Git Diff 与测试均已留下真实证据。SSE 的活动 Run 长连接未单独压测，断线实测发生在已取消 Run 的指挥中心。

## 1. 身份与基础设施

| 项目 | 值 | 状态 |
| --- | --- | --- |
| 登录用户 | `UI Test` / `ui-test-f68c895e@example.test` | 通过 |
| 租户 | `245e2d1a-5e79-4405-8655-0cf77ac81067`（Desktop UI Test） | 通过 |
| 注册设备 | `27cacd73-abe6-4cd1-adef-2b104aa1c73d`（本机 · IntellectualPlatform） | online |
| 项目 | `e6ec2e09-6add-415a-a7ae-66aab73df33f`（IPX E2E-04b Acceptance） | 通过 |
| 仓库 | `047496cb-b862-4e01-9483-246297b6a8d4` / `https://github.com/www318/IntellectualPlatform` | 通过 |
| 设备工作区 | `c49e6527-452f-4a95-ac30-377cf16720fc`，分支 `codex/e2e-04b-desktop-orchestration`，状态 dirty | 通过 |
| 团队 | `ac8ee371-fdbe-48a4-b1bb-2dcca0162a7d`（IPX Multi-Agent Dev） | 通过 |
| 知识库 | `960a26ac-b8bd-4ae6-bc67-40d49032dff2` | 通过 |

说明：仓库工作区在验收时为 dirty（存在未跟踪的验收文档），Worktree 从提交 `87fef1747f341e93c08c34a0690cad20779f37aa` 创建，不包含未提交改动。

## 2. 验收清单

| # | 检查项 | 结果 | 证据 |
| --- | --- | --- | --- |
| 1 | 登录和租户身份正确 | 通过 | Desktop 右上角 `UI Test`；`/api/auth/me` 200 |
| 2 | Registered Device 在线 | 通过 | `/api/devices` `online=true`；本地 runtime WS 已连接 |
| 3 | Project / Repository / Workspace 正确 | 通过 | 项目页显示仓库、默认分支 `main`、设备工作区与 dirty 状态 |
| 4 | Team Plan 与执行 DAG 完全一致 | 通过 | 预览 `t1 → t2`；执行时 `t2` 在 `t1` 完成后 7.2s 启动，无重规划 |
| 5 | 每个子 Agent 使用独立 Worktree | 通过 | `fb4d746d…`（t1）与 `f7d0f5a6…`（t2），分支 `ipx/f4fa8c29/t1`、`ipx/f4fa8c29/t2` |
| 6 | Files Scope 越权操作被拒绝 | 通过 | `file_scope_audit` 记录 `local_read_file .`、`local_apply_patch .` → `deny`，原因 `path is outside the allowed scope` |
| 7 | 真实模型调用成功 | 通过 | `deepseek-flash` 8 次调用，`status=ok`，17,524 tokens |
| 8 | Supervisor Run 能打开 Command Center | 通过 | 看板“打开指挥中心”进入 `Agent 指挥中心`，展示 2 个子 Run 与事件树 |
| 9 | SSE 重连正确恢复事件 | 通过 | Desktop 指挥中心在 edge 重启后事件数保持 11 条、无重复；子 Run `Last-Event-ID: 10` 从 11 续传至 17 |
| 10 | Team 取消能正确处理子 Run | 通过 | 并发提交后 1.5s 取消返回 200；supervisor/child Run 均 `cancelled`；Worktree `cleanup_pending` |
| 11 | Git Diff 和测试结果正确 | 通过 | 两个 Worktree 各 1 个新文件；隔离验证 Worktree 中 `3 passed` |
| 12 | 无未经授权的文件修改 | 通过 | 每个 Worktree 仅新增目标文件；无 tracked 文件修改；越权尝试被审计拒绝 |

## 3. 成功运行证据

- Team Run：`f4fa8c29-fd3f-4ba4-9ca4-4727c8e04044`
- Supervisor Run：`4cf401e4-b251-4168-8ede-1af3692b1b00`
- 目标：新增独立 `APIRouter` 健康检查模块与对应测试
- 结果：`t1`、`t2` 均 `SUCCEEDED`

| 任务 | Agent | 子 Run | Worktree ID | 分支 | 路径 | 结果 |
| --- | --- | --- | --- | --- | --- | --- |
| t1 | Backend Agent `34851da0…` | `6ca3ec75-7708-4d83-8b0e-5b36e5dec6e6` | `fb4d746d-2a9e-4750-a071-c150b797e52d` | `ipx/f4fa8c29/t1` | `…/IntellectualPlatform-ipx-f4fa8c29-t1` | 写入 `services/api/health_ping.py` |
| t2 | Test Agent `07b17f16…` | `c9ec4533-326b-44e5-a33a-5bac3ce8f76f` | `f7d0f5a6-e2d3-4da4-91fa-4206a6076b9b` | `ipx/f4fa8c29/t2` | `…/IntellectualPlatform-ipx-f4fa8c29-t2` | 写入 `tests/test_health_ping.py` |

模型用量（`model_usage`，两次子 Run 合计）：

| 指标 | 值 |
| --- | --- |
| 模型 | `deepseek-flash` |
| 调用次数 | 8 |
| Prompt tokens | 13,909 |
| Completion tokens | 3,615 |
| 总 tokens | 17,524 |
| 成本 | 0.00000000（本地未配置价格表，仅代表未计价） |
| 单次延迟 | 1,997–3,480 ms |

事件流：两个子 Run 各有 17 条事件（sequence 1–17）。Supervisor Run 本身没有事件行，Command Center 通过子 Run 聚合展示；Team Replay 复用的是子 Run 的 `/api/runs/{run_id}/events`。

## 4. Files Scope 审计

成功 Run 的授权记录（全部 allow）：

| 子 Run | 操作 | 路径 | 决策 |
| --- | --- | --- | --- |
| `6ca3ec75…` | local_list_dir | `.` | allow |
| `6ca3ec75…` | local_list_dir | `services/api` | allow |
| `6ca3ec75…` | local_write_file | `services/api/health_ping.py` | allow |
| `c9ec4533…` | local_list_dir | `.` | allow |
| `c9ec4533…` | local_read_file | `services/api/main.py` | allow |
| `c9ec4533…` | local_write_file | `tests/test_health_ping.py` | allow |

越权拒绝记录（来自失败/重试 Run，证明 Scope 生效）：

| 子 Run | 操作 | 路径 | 决策 | 原因 |
| --- | --- | --- | --- | --- |
| `e5445b1c…` | local_apply_patch | `.` | deny | path is outside the allowed scope |
| `d65825ce…` | local_read_file | `.` | deny | path is outside the allowed scope |

## 5. Git Diff 与验证

两个 Worktree 的 `git status --short`：

```text
# t1
?? services/api/health_ping.py

# t2
?? tests/test_health_ping.py
```

`services/api/health_ping.py`：

```python
from fastapi import APIRouter

router = APIRouter()


@router.get("/api/health/ping")
def health_ping():
    return {"status": "pong", "service": "ipx-api"}
```

`tests/test_health_ping.py`：3 个用例，分别断言状态码、`status` 与 `service` 字段。

验证方式：从 `87fef17` 新建一次性验证 Worktree，合并两个 Agent 的新文件后运行：

```text
python3 -m pytest tests/test_health_ping.py -q
...
3 passed
```

该验证 Worktree 已删除，不改变两个 Agent Worktree 的内容。

## 6. 取消验证

- Team Run：`cfdc200c-e3a4-43d6-b88b-5dadf9b0ed5b`
- 提交方式：与 Desktop 相同的 `POST /api/teams/{id}/runs`，在请求仍挂起时并发调用取消
- 取消调用：`POST /api/team-runs/{id}/cancel` → **200** `{"status":"cancelled"}`
- 结果：
  - Team Run：`cancelled`，error `未完成的任务：t1`
  - Supervisor Run `c8e4cded-918d-4c85-ae60-75119b1aca06`：`cancelled`
  - 子 Run `c7155556-f0b8-4238-a7bf-efd5ec4578ff`：`cancelled`
  - Worktree `08d6160d-1744-4544-8ec0-a2a5d09de6fd`：`cleanup_pending`，保留并绑定子 Run
  - 项目 Task `798e6e46-5edb-4088-ad1c-83f43ca0ee41`：保持 `open`，可重试
- Desktop 看板：显示“已取消”、失败列中的任务标注“已取消”、Worktree `ipx/cfdc200c/t1` 与子 Run `c7155556`。

注意：`POST /api/teams/{id}/runs` 会一直保持到整次 Team Run 结束才返回，因此 GUI 的取消必须与提交流并发；本次验证用并发请求复现了这一点。

## 7. SSE 重连验证

子 Run 回放契约：对成功 Run 的 Backend 子 Run `6ca3ec75-7708-4d83-8b0e-5b36e5dec6e6` 执行：

```text
GET /api/runs/6ca3ec75-7708-4d83-8b0e-5b36e5dec6e6/events?after=10
Last-Event-ID: 10
```

服务端从 `id: 11` 开始续传至 `id: 17`，事件顺序连续，无重复。数据库中该 Run 事件数 17、sequence 1–17。

Desktop 客户端断线实测：在 `Agent 指挥中心` 打开已取消 Run 的事件流，事件数显示 11 条；随后执行 `docker restart ipx-edge-1` 断开 SSE，等待 12 秒后客户端自动恢复，事件数仍为 11 条，事件行无丢失、无重复。

说明：本次断线发生在已取消 Run 的指挥中心，而不是仍在执行的活动 Run；活动 Run 的长连接未单独压测。但 Desktop 的 SSE 重连路径与子 Run 的 `Last-Event-ID` 续传契约均已实测。

## 8. 本次暴露并修复的问题

| # | 问题 | 影响 | 修复 |
| --- | --- | --- | --- |
| 1 | `device-gateway` 镜像未复制 `services/agent_runtime/device_catalog.py` | 网关启动即崩溃 | `deployments/docker/device-gateway.Dockerfile` 增加最小复制 |
| 2 | 编码任务硬编码 `Agent 名称 == Workspace Coder` | 自建 Backend / Test Agent 一律 409 | 改为按本机代码读写工具能力校验 |
| 3 | restricted 沙箱把 HIGH 风险的写/补丁工具全部过滤 | Worktree 编码任务永远看不到写入工具 | 仅对 Worktree-scoped Run 放行 `local_write_file` / `local_apply_patch` |
| 4 | `resolve_run_worktree` 只返回 `id`，执行器读取 `worktree_id` | 所有 scoped Run 报“没有授权 Worktree” | 返回值同时提供 `worktree_id` |
| 5 | `_is_local_file_request` 会把编码任务降级为只读工具池 | 规划器看不到写工具，只能输出文本 | 编码任务优先，不再走只读收窄分支 |
| 6 | 子 Run 使用 default 权限模式 | 写工具会进入人工审批并挂起 | Worktree-scoped 子 Run 使用 `permission_mode="auto"`，由 Files Scope 授权与审计兜底 |
| 7 | 本地 DB 的 V135 迁移与提交文件存在漂移 | 缺列、缺授权、缺唯一约束，V136 无法应用 | 本地按提交的 V135 对齐 schema、补齐 `ipx_app` 权限，Flyway repair 后应用 V136 |

代码改动共 6 个文件、69 行：

```text
deployments/docker/device-gateway.Dockerfile
services/agent_runtime/team.py
services/agent_runtime/tool_policy.py
services/api/project_context.py
services/api/routers/agent.py
tests/test_agent_tool_pool.py
```

回归测试：

```text
python3 -m pytest tests/test_agent_tool_pool.py tests/unit/test_scoped_tool_dispatch.py -q
6 passed
```

## 9. 对 E2E-05 的直接输入

1. **子 Worktree 之间不可互相读取**：Test Agent 看不到 Backend Agent 的新文件，只能依赖依赖摘要与接口约定。E2E-05 的 Change Review / Apply 必须先合并上游变更，再运行跨任务测试。
2. **Team 事件没有 Supervisor 聚合流**：每个子 Run 独立 17 条事件，Supervisor 为 0 条。若产品要提供“整次 Team Run 的 SSE Replay”，需要服务端聚合或客户端 fan-out。
3. **Run 提交是长连接**：`POST /teams/{id}/runs` 阻塞到运行结束。长任务需要改为异步提交 + 事件订阅，否则网关/客户端超时会中断。
4. **取消后的 Worktree 生命周期**：本次为 `cleanup_pending`，符合“保留部分结果”的预期。E2E-05 需要提供人工审查后的 cleanup / apply / discard 决策入口。

## 10. 结论

E2E-04b 的 Desktop 多 Agent 编排已经在真实模型、真实设备、真实仓库上完成一次成功的代码修改：Backend Agent 与 Test Agent 在各自 Worktree 中分别写入实现与测试，Files Scope 全程审计，Supervisor Run 可在指挥中心查看，SSE 断线重连后事件列表保持一致，取消路径可正确终止父子 Run 并保留 Worktree。

未关闭项：

- 活动 Run 的 SSE 长连接未单独压测；本次断线实测在已取消 Run 的指挥中心完成。
- 本地 DB 的 V135 漂移修复是一次性环境修复，需在 CI/全新数据库上再跑一次完整迁移验证。
- 本次验收产生的失败 Run 与探针 Worktree 仍保留在本地，作为失败路径证据；正式进入 E2E-05 前应统一清理。
