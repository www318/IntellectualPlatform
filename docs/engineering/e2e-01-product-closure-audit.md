# E2E-01 · IPX 全产品功能闭环审计（只读）

> 基线：`origin/main` @ `000541c`（UI-22 已推送）。
> 审计日期：2026-12-05（Asia/Shanghai）。
> **本轮只读审计：未修改任何业务代码，未提交截图或临时文件。**
> 真实环境：本机 Compose core 栈（API `18000`、Gateway `8080`、Identity `8081`、
> PostgreSQL/Redis/Qdrant/RabbitMQ/RustFS），Vite 桌面壳 `1420`。
> 判定口径：只有本轮实际观察到运行证据的能力才标 `VERIFIED`；页面存在、接口存在、
> 单测通过都不单独构成 `VERIFIED`。

## 1. 结论摘要

IPX 不是「只有页面的空壳」。本轮在真实数据库中观察到：

- **模型调用 4,224 次**（prompt 3,616,747 tokens / completion 688,601 tokens）；
- **执行 Run 成功 1,102 次**，Agent Run 完成 2,106 次，Run 事件 11,253 条；
- **团队运行完成 4 次**，团队任务成功 6 个（DAG 真实跑过）；
- **工具执行完成 1,522 次**；
- **Change Review 会话完成 35 次**，产出 35 个冲突组、36 个决策、6 次人工裁决。

因此「多 Agent 执行、观测、代码审查」这一段的**引擎已经投产**，不应重建。

但用户提出的完整闭环仍有三处硬断点：

| 断点 | 事实 | 影响 |
| --- | --- | --- |
| **项目不绑定代码仓库** | `projects` 表只有名称/描述/状态/owner，无 path/workspace/repo 字段；`execution_runs.project_id` 可空，Desktop 仅在项目页给 `tasks` 传 `project_id` | 「创建项目 → 提出开发目标」无法指向真实仓库 |
| **Desktop 不能发起多 Agent 运行** | Desktop 只有 `listControlTasks`/`cancel`/`resume`；没有任何页面调用 `createControlTask` 或 `POST /teams/{id}/runs`；`TeamsPage` 明确提示「在 Web 端发起一次团队运行」 | 多 Agent 协同只能在 Web/API 发起，Pegasus Desktop 闭环断裂 |
| **审查通过后不能受控应用** | 没有 review→apply/merge/commit/CI 的服务端端点；Tauri 仅有用户手动 `git commit/push/merge`（`git_sync.rs` / `git_history.rs`），与决策/审批无关联 | 「Change Review → 人工审批 → 交付」停在审查，交付仍是手工 |

此外 `files_scope` 与「worktree 绑定 Agent」均无实现，导致多 Agent 并行开发缺少强制文件边界；
新租户虽有内置 Agent，但 `harnesses` / `model-profiles` 为空，首次使用需要先配置。

## 2. 审计方法与证据边界

1. 只读源码：`services/api/routers/*`、`services/agent_runtime/*`、`services/team/*`、
   `services/change_review/*`、`desktop/src`、`desktop/src-tauri`、`deployments/*`。
2. 只读运行证据：对 `ipx-postgres-1` 做 `SELECT count(*)` / 状态分布查询；不写业务数据。
3. 真实 API 探针：注册 2 个一次性审计租户，验证注册/登录/`/api/auth/me` 与租户内资源列表；
   未发起会消耗模型额度的新 Run（模型能力由既有 4,224 次调用记录证明）。
4. 复用既有审计：`docs/engineering/mad-02-00-contract-audit.md`、
   `docs/engineering/multi-agent-dev-audit.md`、`docs/audits/capability-gaps.md`；
   本轮只把它们当线索，关键结论重新对源码/数据库核实。
5. 未覆盖：Tauri 打包应用的 GUI 实机点击验收、CI 远端最近一次执行结果、跨租户攻击性测试。

## 3. 全产品能力矩阵

状态：VERIFIED / IMPLEMENTED / PARTIAL / MISSING / BLOCKED / PLANNED。
「真实验证」列只写本轮观察到的证据。

| # | 能力 | 后端 / 契约 | 持久化 | 权限 / 隔离 | Desktop | Web | 测试 | 真实验证 | 状态 | 关键缺口 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 注册 / 登录 / 刷新 / 登出 | `services/api/routers/auth.py`；`services/api/identity.py` 转发 Java Identity | `tenants/users/refresh_sessions`（V001/V002） | JWT HS256 + tenant claim；`services/api/security.py` | 登录页 | 有 | `tests/` 认证相关 | 实时注册 → `/me` 返回 tenant_id + admin | **VERIFIED** | 无 |
| 2 | 租户隔离 + RLS | `services/api/database.py::connect` 执行 `set_config('app.tenant_id')` | V001 对多表 `ENABLE ROW LEVEL SECURITY` | 非 superuser `ipx_app` 强制 RLS | 全站 | 全站 | 迁移完整性 CI | 新租户 `projects=[]`、`agents` 仅内置；未见跨租户泄漏 | IMPLEMENTED | 未做跨租户攻击性验证 |
| 3 | RBAC / 企业组织 | `services/api/routers/common.py::require_admin`；`auth.py` 组织/部门/用户 | `roles/user_roles/role_permissions/organizations/departments/audit_logs` | admin 依赖注入 | 设置页 | 管理页 | 部分 | 新用户默认 `admin`；未见普通角色端到端用例 | IMPLEMENTED | 部门级数据权限未在业务路由全面落地 |
| 4 | 项目 CRUD | `routers/projects.py`（GET/POST/GET{id}） | `projects/project_members` | tenant_id | `ProjectsPage` 完整接线 | 有 | 有 | 实时 `GET /api/projects` 200 | IMPLEMENTED | **无 repo/路径/工作区字段** |
| 5 | 任务 / 依赖 / 指派 | `routers/tasks.py`（CRUD、dependencies、assignments） | `tasks/task_dependencies/task_assignments` | tenant_id | `ProjectsPage` 创建任务 | 有 | 有 | 数据库 `tasks=1` | IMPLEMENTED | 任务不能直接触发 Agent Run（Desktop） |
| 6 | Agent / 模型 / 版本 | `routers/agent.py`、`model_providers.py`、`model-profiles` | `agents/agent_versions/model_providers/model_profiles` | tenant_id + admin | AgentBoard / CommandCenter 只读 | 有 | `test_agent_versions.py` 等 | 新租户内置 Agent；3 个 active provider | IMPLEMENTED | 新租户无默认 model-profile / harness |
| 7 | Harness（Native / External） | `services/agent_runtime/harness.py`、`external.py`、`routers/harnesses.py` | `harnesses` | 工具事件 fail-closed | HarnessesPage 接线 | 有 | `test_external_harness.py` | 运行时 `harnesses=[]`（新租户） | PARTIAL | 外部进程「先产生副作用再上报」无法前置阻断；无 resume 审批 |
| 8 | Agent Team / DAG | `services/team/control_plane/*`、`services/agent_runtime/team.py`、`routers/team.py` | `agent_team_*`（V042/V112） | 三套状态机、不变量、版本钉住 | 只读看板 | **可创建团队运行** | `tests/agent_team_*` | 4 个 completed team run、6 个成功任务 | **VERIFIED** | Desktop 无发起入口 |
| 9 | 父子委派 | `delegation.py`、`delegation_policy.py`、`delegation_limits.py`、`routers/delegation.py` | `agent_runs.parent_run_id`、槽位计数 | 深度/并发/总数/时长限制 | Timeline 展示 | 有 | `tests/unit` | 运行记录存在父子链 | IMPLEMENTED | 缺 `files_scope`，子 Agent 写入边界靠约定 |
| 10 | 隔离执行（Worktree / 文件授权） | `desktop/src-tauri/src/workspace/git_local.rs::checked_worktree_path` | 无 worktree↔task 字段 | 路径校验（绝对路径、禁 `..`、父目录内） | **手动** Git worktree UI | 无 | Rust 单测 | 4 个 `agent_workspaces`（服务端沙箱快照） | PARTIAL | **worktree 不绑定 Agent/Task；`files_scope` 全库无实现** |
| 11 | 本地工具 / 终端 / 编辑器 / 浏览器 | `desktop/src-tauri` workspace、`services/tool_runtime`、`device_gateway` | `tool_executions` | 工具名 + 风险级 + 设备授权 | 完整 | 无 | `tests/test_agent_tool_pool.py` 等 | 1,522 次工具执行完成 | **VERIFIED** | 文件级 scope 缺失；浏览器/终端预算仅部分 |
| 12 | MCP / Skills / 连接器 | `mcp_client.py`、`mcp_gateway.py`、`skill_engine`、`connector_hub` | `mcp_servers/tools/skills` | Streamable HTTP only | McpPage / SkillsPage 接线 | 有 | `test_mcp_transport.py` | 页面可读；新租户 skills 为空 | PARTIAL | Legacy SSE / STDIO 未实现；Skill 遵循度不可度量 |
| 13 | Run / Trace / Timeline / Token / 成本 | `routers/runs.py`、`agent_stream.py`、SSE `runs/{id}/events` | `execution_runs/run_events/model_usage/cost_entries` | tenant_id | Timeline / CommandCenter / Costs 全接线 | 有 | `desktop` 单测 + SSE 测试 | 11,253 事件；4,224 次模型调用；1,102 成功 Run | **VERIFIED** | 单次 Run 的 policy/skill/tool 版本关联不完整 |
| 14 | Change Review 流水线 | `services/change_review/*`、`routers/change_review_sessions.py` | 22 张 `change_review_*` 表 | tenant_id + 角色 | 9 个页面全接线；`ChangeReviewNewPage` 读本机真实 Git diff | 有 | `tests/change_review/*` + 3 个 Playwright spec | 35 个 completed session、35 冲突组、36 决策 | **VERIFIED** | 见 #15/#16 |
| 15 | Validation | `services/change_review/validator/validation_engine.py`（确定性、无 LLM） | `validation_runs/checks` | 幂等键 + 状态机 | 会话/报告展示 | 有 | `tests/change_review` | 仅 1 次 validation run（SUCCEEDED） | PARTIAL | 未在每次决策后自动执行；UI 未强制 |
| 16 | 人工审批 / 人工复核 | `change_review/conflict_resolution/human_review.py`、`approval_workflow`、飞书卡片 | `human_decisions/human_review_*`、`tool_approvals` | 审批人校验 + 版本 + 幂等 | HumanReview 页 | 有 | `test_change_review_human_review_api.py` | 6 次人工裁决（REJECT×5 / ACCEPT×1） | IMPLEMENTED | 审批结果未驱动交付；分配/过期策略有限 |
| 17 | 受控交付 / CI | **无 review→apply/merge/commit API**；Tauri 手动 `git_commit/push/merge` | `artifacts` 仅存产物 | 本地路径校验 | 手动 Git 面板 | 无 | Rust 单测 | 未见自动交付记录 | PARTIAL | **最大闭环断点**：审批通过后仍需人工应用 |
| 18 | Memory / 经验沉淀 | `routers/memory.py`、`agent_runtime/memory.py`、`memory_governance.py` | `memories/context_*` | owner-scoped | MemoryPage 可增删查 | 有 | `test_agent_memory.py` | 页面与接口可用 | IMPLEMENTED | 运行结束不自动沉淀；依赖用户显式「记住」 |
| 19 | 跨页面联动 | UI-21 路由契约（`router.ts` ID_VIEWS） | — | — | 深链/标签/参数 | 有 | 路由单测 + 截图 | UI-21/UI-22 已验收 | **VERIFIED** | 任务标签文案与页面标题不一致（已记录） |
| 20 | 安装 / 启动 / 部署 / 健康 | Compose core + prod overlay；CI 15 job | PostgreSQL 系统事实源 | 非 superuser / secrets | Tauri 0.1.0（有 dmg/macos 产物） | 静态站 | CI | API health/ready ok、gateway 200、identity 401（在线） | PARTIAL | Tauri GUI 未实机验收；identity 无公开健康端点 |

## 4. 端到端流程图

实线 = 本轮已确认真实连通；虚线 = 代码存在但未接线或需人工绕行。

```mermaid
flowchart LR
  A[创建项目] -->|"projects API<br/>无 repo 绑定"| B[提出开发目标]
  B -->|"Desktop: 仅工作台对话"| C[Agent 执行]
  B -.->|"Web: /teams/{id}/runs"| D[多 Agent Team]
  D --> E[DAG 调度]
  C --> E
  E --> F[隔离执行<br/>worktree 手动 / 无 files_scope]
  F --> G[Run / Trace / Timeline / Token]
  G --> H[Change Review<br/>digest→session→findings→decisions]
  H --> I[Validation<br/>引擎存在但未自动触发]
  I --> J[人工审批<br/>human review]
  J -.->|"无 apply/CI 端点"| K[交付<br/>手动 git commit/push]
  G --> L[Memory / Skills<br/>手动或显式记忆]
  H --> M[报告 / 审计记录]
```

关键断点：

1. **A → B**：项目没有仓库/工作区字段，无法把「IPX 仓库」作为项目上下文传给执行。
2. **B → D**：Desktop 无团队发起入口；必须去 Web。
3. **F**：Agent 与 worktree 无绑定；`files_scope` 不存在，并行写入无强制隔离。
4. **J → K**：审批通过后没有受控应用/合并/CI 触发，闭环靠人工。

## 5. 真实功能缺口

### 5.1 P0 — 阻断「IPX 开发 IPX」的核心缺口

1. **项目↔仓库/工作区绑定缺失**
   证据：`projects` 列仅 `id/tenant_id/name/slug/description/status/created_by/created_at/updated_at/owner_id`；
   `agent_workspaces` 只有 `run_id/snapshot_key`，无 `project_id`/本地路径。
   影响：任务、Run、审查无法共享同一「项目仓库」上下文。
2. **Desktop 缺少多 Agent / 任务控制发起入口**
   证据：`desktop/src/app/api.ts` 只导出 `listControlTasks/get/cancel/resume/input/wait`；
   全仓 `createControlTask` 无页面调用；`TeamsPage` 空态文案要求去 Web 发起。
3. **文件级写入边界缺失**
   证据：全库搜索 `files_scope`/`file_scope`/`allowed_paths`/`path_allowlist` 无命中。
   影响：多 Agent 并行开发只能靠提示词约定，不能强制「只改这些文件」。
4. **Worktree 与 Agent/Task 未绑定**
   证据：`git_worktree_*` 仅作为 Desktop 手动操作；`agent_team_tasks`/`tasks` 无 worktree 字段。
5. **审查通过无法受控应用**
   证据：服务端无 apply/merge/commit 路由；Tauri `git_sync.rs` 的手动 Git 能力与
   `change_review_decisions`/`human_decisions` 无关联；无 CI 触发端点。
6. **新租户开箱不可执行**
   证据：实时探针显示新租户 `harnesses=[]`、`model-profiles=[]`（仅有内置 Agent）。
   需要先配置模型供应商/Profile/Harness，首个 Run 才能稳定执行。

### 5.2 P1 — 影响闭环质量

7. **Validation 未纳入默认流程**：36 个决策只产生 1 次 validation run；引擎是确定性的、可幂等，
   但没有在决策后自动触发或在 UI 上阻断未验证决策。
8. **Memory 无自动沉淀**：运行结束不写入 `memories`；仅手动 API 或问题里的显式「记住」。
9. **MCP 传输覆盖不足**：仅 Streamable HTTP；Legacy SSE / STDIO 未实现。
10. **外部 Harness 安全前置不足**：只能检测到 `tool_call_started` 后终止，无法证明副作用前已阻断。
11. **契约漂移风险**：既有 MAD-02 审计记录 398/463 个操作响应 schema 为空、无 OpenAPI→TS 生成。

### 5.3 P2 — 可运维与规模化

12. Tauri GUI 实机验收与安装包回归缺失（有 dmg/macos 产物，但本轮未启动）。
13. Identity 无公开 health 端点（8081 根路径 401），网关/编排层健康检查覆盖不完整。
14. 全链路成本/延迟/失败原因未按 trace/run/policy 版本统一关联。

## 6. 已实现但未接线

| 能力 | 实现位置 | 未接线表现 |
| --- | --- | --- |
| 任务控制面创建 Run | `routers/task_control.py::POST /api/task-control/tasks` | Desktop 无调用；仅列表/取消/恢复 |
| 团队运行创建 | `routers/team.py::POST /api/teams/{id}/runs` | Web 已接；Desktop 只读 |
| 团队 DAG / 委派限制 | `services/agent_runtime/team.py`、`delegation_limits.py` | Desktop 无双 Agent 运行发起入口 |
| Worktree | `git_local.rs` | 与 `tasks`/`agent_team_tasks` 无字段关联 |
| Validation 引擎 | `change_review/validator/*` | 决策后不自动执行，依赖显式调用 |
| Memory 提取 | `agent_runtime/memory.py` | 仅显式「记住」触发，运行结束不沉淀 |
| 本地 Git 提交/推送/合并 | `git_sync.rs`、`git_history.rs` | 与审查决策/审批无关联 |
| 飞书审批卡片 | `feishu_connector/approval_cards.py` | 只覆盖工具审批，不驱动代码交付 |

## 7. 安全与权限缺口

| 缺口 | 证据 | 风险 |
| --- | --- | --- |
| 无文件级 scope | 全库无 `files_scope` | 并行 Agent 越界写文件无法强制阻断 |
| 外部 Harness 旁路 | `agent.py::_execute_external_run` 事件触发后终止 | 子进程可能在事件前已产生副作用 |
| 审批与执行参数未绑定 | ACP permission 直接 `cancelled` | 审批通过不等于同一参数被授权执行 |
| 工具重试/取消策略不统一 | `mcp_gateway.py` 有超时/熔断，但无通用取消/幂等重试 | 副作用工具可能重复执行 |
| 新租户默认 admin | 实时探针 `/me` 返回 `roles:["admin"]` | 生产需确认首个用户角色策略 |
| 跨租户攻击测试缺失 | 仅验证租户内隔离 | RLS 策略回归风险 |

## 8. 测试与部署阻塞项

- **测试规模**：`tests/` 189 个条目（含 35 个 unit 子目录）；`tests/change_review/*`、
  `tests/agent_team_*`、`tests/test_external_harness.py` 等覆盖核心链路。
- **E2E 覆盖有限**：`e2e/tests` 仅 3 个 Playwright spec（dashboard / decisions / human-review），
  未覆盖「项目→Run→审查→审批→交付」全链路。
- **CI**：`.github/workflows/ci.yml` 15 个 job，覆盖 contracts/Python/Go/Java/Rust/原生/web/desktop/tauri。
- **本轮未执行**：未跑全量 pytest/Playwright，未启动 Tauri GUI，未验证远端 CI 最近结果。
- **部署**：Compose core 栈在线；API `/api/health` 与 `/api/health/ready` 均 200，
  Gateway `/api/health` 200，Identity 服务在线但根路径 401。
- **Tauri**：`productName=Pegasus`、`version=0.1.0`、存在 dmg/macos 产物；GUI 实机未验收。

## 9. 增量开发计划（按 P0/P1/P2）

> 原则：复用既有状态机、DAG、Change Review 与工具权限，不新建顶级工作台、不重建第二套任务系统。

### P0（建议下一批实施）

| 任务 | 内容 | 依赖 | 验收 |
| --- | --- | --- | --- |
| E2E-02 | Desktop Tauri 实机验收：启动、工作区、Git、终端、浏览器 | 打包产物 | 真机截图 + 操作录像 + 失败日志 |
| E2E-04a | `projects` 增加仓库/工作区绑定（路径或 workspace_id），Run/Task 继承项目上下文 | V 迁移 + projects API | 以 IPX 仓库为项目创建一次 Run |
| E2E-04b | Desktop 增加「从任务/项目发起 Agent 或 Team 运行」入口，复用 `/task-control/tasks` 与 `/teams/{id}/runs` | 现有 API | Desktop 内完成一次多 Agent 运行 |
| E2E-04c | `files_scope` + worktree↔task 绑定，在工具执行层强制校验 | `tool_policy`/`execution.py` | 越界写入被拒绝并留痕 |
| E2E-05a | 决策后自动执行 Validation，未通过时阻断人工审批 | `validator` | 新决策 100% 有 validation run |

### P1

| 任务 | 内容 |
| --- | --- |
| E2E-05b | 审查/审批 → 受控 apply/commit/CI 门禁（先支持单仓库、单分支、人工确认） |
| E2E-06 | 运行结束自动提取 Memory（可关闭），并记录来源 Run/Agent |
| E2E-07 | 普通角色/部门级权限端到端用例，跨租户攻击性测试 |
| E2E-08 | 全链路 trace/成本/失败原因关联，补齐配额、取消、重试策略 |
| — | OpenAPI→TypeScript 类型生成并接入 CI（MAD-02 后续） |
| — | MCP Legacy SSE / STDIO adapter（带命令 allowlist 与隔离） |

### P2

| 任务 | 内容 |
| --- | --- |
| REL-01 | 安装包签名、自动更新、部署环境矩阵 |
| REL-02 | 首个完整产品版本：上述 P0/P1 全部通过后的发布验收 |

## 10. 对「让 IPX 自己完成一次 IPX 功能开发」的判断

**可行，但当前只能完成「执行 + 审查」两段，不能完成「立项 + 隔离 + 交付」三段。**

- 可以做到：Desktop 工作台对话发起 Run；多 Agent/Team 通过 Web 或 API 运行；
  Change Review 读取本机真实 Git diff 并完成多角色审查、冲突裁决、人工复核。
- 不能做到：把 IPX 仓库声明为一个项目并让任务自动继承；让 Desktop 直接发起团队开发；
  给每个 Agent 强制文件边界与独立 worktree；审批通过后自动应用改动并触发 CI。

因此建议把 E2E-04 拆成 4a/4b/4c 三个小步先打通「项目→多 Agent→隔离执行」，
再进入 E2E-05b 的受控交付。完成这两段后，才有条件实现「IPX 开发 IPX」的里程碑。

## 11. 证据附录

### 11.1 运行数据（只读查询，审计时点）

| 表 | 观测 |
| --- | --- |
| `execution_runs` | succeeded 1102 / queued 70 / running 19 / failed 17 / waiting_approval 17 / waiting_input 9 / cancelled 2 |
| `agent_runs` | completed 2106 / queued 63 / failed 34 / running 14 / waiting_input 9 / waiting_approval 4 / cancelled 2 |
| `agent_team_runs` | completed 4 |
| `agent_team_tasks` | SUCCEEDED 6 |
| `change_review_sessions` | completed 35 / prepared 2 |
| `change_review_decisions` | 36（全部 CONFIRMED） |
| `change_review_conflict_groups` | 35 |
| `change_review_validation_runs` | 1（SUCCEEDED） |
| `change_review_human_decisions` | 6（REJECT×5 / ACCEPT×1） |
| `tool_executions` | completed 1522 / expired 10 / failed 7 / succeeded 3 / rejected 2 / running 2 |
| `run_events` | 11,253 |
| `model_usage` | 4,224 次；prompt 3,616,747；completion 688,601 |
| `model_providers` | 3 个 active（Browser Provider、DeepSeek×2） |
| `tenants` | 277（不含本轮 2 个一次性探针租户） |
| `projects / tasks / agent_workspaces` | 2 / 1 / 4 |

### 11.2 实时 API 探针

```text
POST /api/auth/register  -> access_token / refresh_token / tenant_slug
GET  /api/auth/me        -> tenant_id + roles ["admin"]
GET  /api/projects       -> 200 []
GET  /api/agents         -> 200（内置 Code Explorer 等）
GET  /api/teams          -> 200 []
GET  /api/harnesses      -> 200 []
GET  /api/model-profiles -> 200 []
GET  /api/knowledge-bases-> 200 []
GET  /api/costs          -> 200 []
```

服务健康：

```text
18000 /api/health       -> {"status":"ok","service":"ipx-api"}
18000 /api/health/ready -> {"status":"ready"}
8080  /api/health       -> 200
8081  /                  -> 401（Identity 在线，需认证）
```

### 11.3 关键源码位置

- 认证/隔离：`services/api/routers/auth.py`、`services/api/security.py`、
  `services/api/database.py`、`services/identity-java/.../AuthService.java`、
  `deployments/postgres/migrations/V001__identity_and_tenant_security.sql`
- 项目/任务：`services/api/routers/projects.py`、`services/api/routers/tasks.py`、
  `desktop/src/app/pages/ProjectsPage.tsx`
- Agent/团队/委派：`services/api/routers/agent.py`、`services/agent_runtime/team.py`、
  `services/agent_runtime/delegation*.py`、`services/team/control_plane/*`
- 隔离执行：`desktop/src-tauri/src/workspace/git_local.rs`、`git_sync.rs`
- Change Review：`services/change_review/service.py`、
  `services/change_review/validator/validation_engine.py`、
  `desktop/src/app/ChangeReviewNewPage.tsx`
- 观测：`services/api/routers/runs.py`、`services/api/routers/agent_stream.py`、
  `desktop/src/app/pages/AgentTimelinePage.tsx`、`CostsPage.tsx`
- 部署：`deployments/compose/compose.yaml`、`.github/workflows/ci.yml`、
  `desktop/src-tauri/tauri.conf.json`

## 12. 本轮未做与后续入口

- 未修改任何业务代码、未新增迁移、未提交截图。
- 未执行全量测试与 Playwright；未启动 Tauri GUI；未调用会消耗额度的新模型 Run。
- 下一步建议：先由用户确认 P0 范围（E2E-02 / E2E-04a/b/c / E2E-05a），
  再进入实施；实施阶段每个任务单独提交、单独验收，不在一个提交里混合多个闭环。
