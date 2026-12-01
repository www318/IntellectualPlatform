# 外部 Harness 适配与桌面 Worktree/检查点规格

更新日期：2026-11-30
状态：已实现

关联研究：
- T3 Code 控制平面（外部 Harness / 统一事件 / 控制面）
- Orca Agent 开发环境（Worktree 隔离 / 检查点 / 桌面控制面）

## 1. 目标

把两份研究文档中已确认的两项 P0 缺口落成可运行能力：

1. **外部 Harness 执行**：Harness Center 注册的命令行 Harness 可以被 Agent 直接执行，支持最小 `ipx-jsonl` 协议与最小 ACP（Agent Client Protocol）JSON-RPC 协议，运行记录、步骤、用量与事件进入现有执行索引。
2. **桌面 Git Worktree 与检查点**：桌面工作区可以创建/列出/删除 Git Worktree，并用隐藏 ref `refs/ipx/checkpoints/*` 创建、列出、恢复检查点，不污染用户分支与提交历史。

## 2. 非目标（本轮不做）

- 移动端/远程 Runtime Provider、Visual Debugger、独立 CLI、插件 SDK、ACP 市场。
- 外部 Harness 的流式 token 级增量持久化（`delta` 仍只走内存 SSE，不入库）。
- 外部 Harness 的权限代理（无法在平台侧约束第三方进程；`read_only` 直接拒绝）。
- Worktree 的自动清理、检查点保留策略/配额、检查点删除。
- 新建设计文档以外的说明文档；只更新 `docs/progress.md`。

## 3. 现状（已核对）

- `services/agent_runtime/harness.py` 只注册 `native`；`resolve_harness()` 已读取 `harnesses.kind/enabled/capabilities`，但 `HarnessConfig` 不含运行配置，外部 kind 会抛 `HarnessUnavailable`。
- `services/api/routers/models.py` 的 `HarnessRequest`/`HarnessUpdateRequest` 已支持 `config_schema`，但没有 `config`；`harnesses` 表没有实例配置列。
- `services/api/routers/agent.py::execute_agent_run()` 已解析 Harness、创建 `agent_runs`/`execution_runs`、先落库再广播事件；始终走 native planner/execute_plan。
- `services/api/execution_events.py` 的 `PERSISTED` 与 `map_event()` 不识别消息、工具调用、用量与 Harness 启动事件；契约 enum 同步缺失。
- `desktop/src-tauri/src/workspace.rs` 已有 git status/diff/commit/stage/discard/branches/checkout/stash 与单测；没有 worktree/checkpoint。
- `desktop/src/workspace.ts`、`desktop/src/views/workspace.ts`、`desktop/src/style.css` 已有 Git 面板与 stash UI，可复用交互模式。
- 迁移目录最新为 `V052__templates_and_plugins.sql`；`services/api/database.py` 的 `REQUIRED_SCHEMA_VERSION` 仍为 51。

## 4. 设计 A：外部 Harness

### 4.1 数据库与配置模型

新增 `deployments/postgres/migrations/V053__harness_external_config.sql`：

```sql
ALTER TABLE harnesses
    ADD COLUMN IF NOT EXISTS config_json JSONB NOT NULL DEFAULT '{}'::jsonb;
```

- `services/api/database.py`：`REQUIRED_SCHEMA_VERSION = 53`。
- 执行 `bash scripts/sync_migrations.sh` 同步 Java 迁移目录。
- `harnesses.config_json` 存实例配置，不做 DB 约束；合法性在 API 与执行器两处校验。

`config` 结构（仅非 `native`）：

| 字段 | 必填 | 约束 | 默认 |
| --- | --- | --- | --- |
| `command` | 是 | `list[str]`，1–64 项，每项 1–1024 字符、无 NUL，总长 ≤ 8192 | — |
| `protocol` | 否 | `ipx-jsonl` 或 `acp` | `ipx-jsonl` |
| `timeout_seconds` | 否 | 整数 1–3600 | `600` |
| `env` | 否 | 环境变量名列表，0–32 个，`[A-Za-z_][A-Za-z0-9_]*` | `[]` |

- `kind == "native"` 时 `config` 必须为空对象，否则 422。
- `kind == "acp"` 时强制协议为 `acp`；其他非 native kind（如 `external`、`openhands`、`codex`）由 `config.protocol` 决定线协议，均可执行。
- `env` 只允许“变量名”，执行器从服务进程环境里取值；配置里不能写入密钥值。

### 4.2 API 变更

- `services/api/routers/models.py`
  - `HarnessRequest.config: dict = Field(default_factory=dict)`
  - `HarnessUpdateRequest.config: dict | None = None`
- `services/api/routers/harnesses.py`
  - 新增 `_validate_harness_config(kind: str, config: dict) -> dict`：按 4.1 规则清洗/校验，返回规范化配置。
  - `create_harness`：校验后写入 `config_json`。
  - `update_harness`：允许更新 `config`（按当前 `kind` 校验，`kind` 不可改）。
  - `_harness()` 响应增加 `"config": _json(row["config_json"], {})`。
- `services/agent_runtime/harness.py`
  - `HarnessConfig` 增加 `config: dict[str, Any]`。
  - `resolve_harness()` SELECT `h.config_json` 并解析。
  - `adapter_for(kind, config=None)`：
    - `native` → `NativeHarness`
    - 其他 kind → `ExternalHarness(protocol=...)`；缺少合法 `command` 时抛 `HarnessUnavailable("Harness 未配置可执行命令")`
- Desktop
  - `desktop/src/types.ts`：`Harness` 增加 `config: Record<string, unknown>`；`HarnessInput` 增加 `config?: Record<string, unknown>`。
  - `desktop/src/views/harnesses.ts`：新建表单在非 native kind 下显示“运行配置（JSON）”文本域；卡片展示 `protocol` 与 `command[0]`；提交时 JSON 解析失败在前端报错。
  - 本轮不做“已有 Harness 的内联配置编辑”，配置可在创建时写入（PATCH API 已可用）。

### 4.3 外部执行器

新增 `services/agent_runtime/external.py`：

- 数据结构：
  - `ExternalStep(step_id, tool, arguments, result, status, error, duration_ms)`
  - `ExternalUsage(model, prompt_tokens, completion_tokens)`
  - `ExternalResult(answer, citations, usage, steps)`
  - `ExternalHarnessError(message, timeout: bool = False)`
- 入口：
  ```python
  async def run_external_harness(
      *, config: dict, workspace_dir: str, question: str, run_id: str,
      tenant_id: str, agent_id: str, permission_mode: str,
      emit: Callable[[dict], Awaitable[None]],
  ) -> ExternalResult
  ```
- 进程：`asyncio.create_subprocess_exec(*command, cwd=workspace_dir, env=_environment(config, ...), stdin=PIPE, stdout=PIPE, stderr=PIPE, limit=2*1024*1024, start_new_session=True)`。
- 环境变量：仅继承 `PATH/HOME/LANG/LC_ALL/TMPDIR/TEMP/TMP/SHELL/USER` + `config.env` 白名单中且服务进程存在的变量 + `IPX_RUN_ID/IPX_TENANT_ID/IPX_AGENT_ID/IPX_PERMISSION_MODE`。
- 超时：`asyncio.wait_for` 包裹整个交互；超时先 `terminate()`，3 秒后 `kill()`，POSIX 下杀进程组；抛 `ExternalHarnessError("外部 Harness 执行超时（Ns）", timeout=True)`。
- stderr：并发读取并最多保留 64 KiB，用于错误详情，不进入事件。
- stdout：逐行读取；单行超过 2 MiB 抛错；JSON 解析失败只记录一条诊断事件并继续（最多忽略 20 行），避免第三方日志直接毁掉运行。
- 退出码非 0 且未收到 `final`/`stopReason` → 抛错，错误详情带 stderr 尾部（≤ 2000 字符）。

#### `ipx-jsonl` 协议

stdin 写入一行后关闭：

```json
{"type":"run","protocol":"ipx-jsonl","run_id":"...","question":"...","agent_id":"...","permission_mode":"default","workspace":"/abs/path"}
```

stdout 逐行事件（未知 `type` 忽略）：

| 事件 | 行为 |
| --- | --- |
| `{"type":"message","text":"..."}` | `emit({"type":"message","text":...})`；累计为答案候选 |
| `{"type":"tool_call","call_id":"c1","tool":"read_file","arguments":{...}}` | 新建步骤，`emit({"type":"tool_call_started","step_id":call_id,"tool":...})` |
| `{"type":"tool_result","call_id":"c1","status":"completed"|"failed","result":...,"error":"..."}` | 结束步骤，`emit({"type":"tool_call_finished",...})` |
| `{"type":"usage","model":"...","prompt_tokens":1,"completion_tokens":2}` | `emit({"type":"usage",...})` |
| `{"type":"final","answer":"...","citations":[...]}` | 运行成功，final 覆盖累计答案 |
| `{"type":"error","message":"..."}` | 抛 `ExternalHarnessError` |

结束时仍未收到 `tool_result` 的步骤：状态置 `failed`，错误 `harness finished without a tool_result`，并补发 `tool_call_finished`。

#### `acp` 协议（最小实现）

- 换行分隔的 JSON-RPC 2.0。
- 顺序：`initialize`（`protocolVersion: 1`）→ `session/new`（`cwd=workspace_dir`, `mcpServers: []`）→ `session/prompt`（`prompt: [{type:"text", text: question}]`）。
- 处理 `session/update` 通知：
  - `agent_message_chunk` 且 content 为 text → `message`
  - `tool_call` → `tool_call_started`，`toolCallId` 作为 `step_id`，`title` 作为工具名
  - `tool_call_update` → `tool_call_finished`；`status` 为 `completed` 视为成功，其余失败
- `session/request_permission`：回复 `{"outcome":{"outcome":"cancelled"}}`，并 `emit` 一条 `message` 说明“外部 Harness 请求权限，已按平台策略拒绝”。
- 其他服务端请求统一回 JSON-RPC `-32601`（不支持）；服务端错误响应转 `ExternalHarnessError`。
- `stopReason == "cancelled"` 视为失败；其他终态视为完成。

### 4.4 Run 生命周期集成

`services/api/routers/agent.py::execute_agent_run()`：

1. Harness 解析改为**始终执行**（新 Run 与恢复 Run 均解析），`HarnessUnavailable` 仍返回 400。
2. 解析后、创建 Run 前：若 `harness.kind != "native"` 且 `mode == "read_only"`，返回 400（外部进程无法被只读沙箱约束）。
3. `bound_tools` 为空时，仅 native 抛 403；外部 Harness 允许没有平台绑定工具。
4. `queue_only` 分支保持不变（外部 Harness 也先排队）。
5. 在 `queue_only` 返回之后、`remember_from_question` 之前插入：
   ```python
   if harness_config and harness_config.kind != NATIVE_KIND:
       return await _execute_external_run(...)
   ```
6. 新增模块级异步函数 `_execute_external_run(...)`（放 `execute_agent_run` 之后）：
   - `workspace = ensure_workspace(db, tenant, auth["sub"], agent_id, run_id=run_id)`；`workspace_dir(tenant, workspace["id"])`。
   - `emit({"type":"harness_started","harness_id":...,"harness_kind":...,"protocol":...})`。
   - 调 `run_external_harness(..., emit=emit)`。
   - 失败：`agent_runs.status='failed'`、写 `error`、`emit({"type":"error","detail":...})`，抛 504（超时）或 502。
   - 成功：
     - 按顺序写 `agent_run_steps`（`step_index` 1..n，字段同 native，`ON CONFLICT(run_id,step_index)`）。
     - 删除旧 assistant 消息并插入新 assistant 消息（与 native 相同 SQL）。
     - `agent_runs.status='completed'`、写 `answer`。
     - 有 usage 时调用 `services.model_gateway.usage.record_usage(..., purpose="answer", model=..., prompt_tokens=..., completion_tokens=..., run_id=run_id, details={"harness": name})`。
     - `audit(..., "agent.run.completed", ...)`，`learning.create_candidate_from_run`（异常吞掉）。
     - `emit({"type":"answer",...})`、`emit({"type":"done","status":"completed",...})`。
     - 返回结构与 native 对齐：`run_id/conversation_id/status/question/answer/citations/plan/steps/summary/mode`；`plan` 为 `{"question":..., "steps":[]}`，`mode="external-harness"`。

### 4.5 事件与契约

`services/api/execution_events.py`：

- `PERSISTED` 增加：`message`、`tool_call_started`、`tool_call_finished`、`usage`、`harness_started`。
- `map_event()` 新增映射：

| 内部事件 | execution 事件 | payload 关键字段 |
| --- | --- | --- |
| `message` | `execution.message.created` | `chars`, `role="assistant"` |
| `tool_call_started` | `execution.tool.started` | `step_id`, `tool` |
| `tool_call_finished`（成功） | `execution.tool.succeeded` | `step_id`, `tool`, `latency_ms` |
| `tool_call_finished`（失败/其他） | `execution.tool.failed` | 同上 + `error`（≤1000） |
| `usage` | `execution.usage.reported` | `prompt_tokens`, `completion_tokens`, `model`（≤160） |
| `harness_started` | `execution.harness.started` | `harness_id`, `harness_kind`, `protocol` |

- 这些事件不改变 `execution_runs.status`（`index_status=None`），只有 `error`/`done` 改状态。

`contracts/json-schema/execution-run-event.v1.schema.json`：`event_type.enum` 增加上述 6 个值。

### 4.6 安全边界

- 命令与参数按数组执行，绝不经过 shell；拒绝 NUL。
- cwd 只能是平台分配的工作区目录。
- 默认不继承服务进程的密钥环境变量；只有显式 `env` 白名单变量会传入。
- 总时限与单行输出上限防止挂死与内存耗尽。
- `read_only` 不对外部 Harness 提供虚假保证，直接 400。

## 5. 设计 B：桌面 Git Worktree 与检查点

### 5.1 Rust 数据结构与函数

`desktop/src-tauri/src/workspace.rs`：

```rust
#[derive(Serialize)]
pub struct GitWorktree { path: String, branch: String, head: String, locked: bool }

#[derive(Serialize)]
pub struct GitCheckpoint { id: String, commit: String, message: String, created_at: String }
```

- `pub fn git_worktree_list(&Workspace) -> Result<Vec<GitWorktree>, FsError>`
  - `git worktree list --porcelain` 解析 `worktree/HEAD/branch/locked`；detached 时 `branch="(detached)"`。
- `pub fn git_worktree_create(&Workspace, path: &str, branch: &str) -> Result<Vec<GitWorktree>, FsError>`
  - `branch` 复用 `checked_branch()`；已被 `refs/heads/<branch>` 占用则返回可读错误。
  - `path` 必须是绝对路径、允许不存在；其父目录必须存在且位于**仓库父目录之内**；不得等于仓库根、不得落在仓库根内部、不得包含 `..` 组件。
  - 执行 `git worktree add -b <branch> <path>`，返回最新列表。
- `pub fn git_worktree_remove(&Workspace, path: &str, force: bool) -> Result<Vec<GitWorktree>, FsError>`
  - 只允许删除列表中且不是主工作树的路径；`force` 决定是否 `--force`；返回剩余列表。
- `pub fn checkpoint_create(&Workspace, message: &str) -> Result<GitCheckpoint, FsError>`
  - `git add -A` → `git write-tree` → `git commit-tree <tree> [-p HEAD] -m <message>` → `git update-ref refs/ipx/checkpoints/<id> <commit>`。
  - `commit-tree` 使用 `-c user.name=IPX Checkpoint -c user.email=checkpoint@ipx.local`，不依赖用户 Git 身份。
  - `id = format!("{:x}", SystemTime::now().duration_since(UNIX_EPOCH).as_nanos())`。
  - 还原索引：有 HEAD 时 `git reset`（mixed，保留工作区文件）；无 HEAD 时 `git read-tree --empty`。
  - `message` 去空白，空则 `checkpoint`，最长 200 字符。
- `pub fn checkpoint_list(&Workspace) -> Result<Vec<GitCheckpoint>, FsError>`
  - `git for-each-ref --sort=-creatordate --format=%(refname)%00%(objectname)%00%(creatordate:iso-strict)%00%(subject) refs/ipx/checkpoints`。
- `pub fn checkpoint_restore(&Workspace, id: &str) -> Result<GitStatus, FsError>`
  - `id` 仅允许 `[0-9a-f]{6,32}`；ref 不存在报错。
  - `git read-tree --reset -u refs/ipx/checkpoints/<id>`，返回 `git_status()`。
  - 文档/UI 明示：恢复会覆盖已跟踪文件，未跟踪文件保留。

### 5.2 Tauri 命令

在 `workspace.rs` 增加并注册到 `lib.rs` 的 `generate_handler!`：

- `workspace_git_worktree_list`
- `workspace_git_worktree_create(path, branch)`
- `workspace_git_worktree_remove(path, force)`
- `workspace_git_checkpoint_create(message)`
- `workspace_git_checkpoint_list`
- `workspace_git_checkpoint_restore(id)`

全部走现有 `blocking()`，错误转 `String`。

### 5.3 前端

- `desktop/src/workspace.ts`
  - 新增 `GitWorktree`、`GitCheckpoint` 接口与 6 个 API 方法，命令名与 5.2 一致。
- `desktop/src/views/workspace.ts`
  - Git 面板在 Stash 之前增加“工作树”区块：路径输入、分支输入、创建按钮、列表（分支、路径、当前标记、删除按钮）。
  - 增加“检查点”区块：说明输入、创建按钮、列表（时间、说明、短 commit、恢复按钮）；恢复前 `confirm`。
  - 状态字段：`worktrees/worktreesLoading/worktreesError/worktreePath/worktreeBranch/worktreeBusy`、`checkpoints/.../checkpointMessage/checkpointBusy`。
  - 刷新函数与现有 branches/stashes 一起加载；事件处理沿用现有 `data-ws-*` 委托模式。
- `desktop/src/style.css`
  - 复用 `.ws-stash*` 视觉，新增 `.ws-worktrees`、`.ws-worktree-row`、`.ws-checkpoints`、`.ws-checkpoint-row` 等少量样式。

## 6. 文件清单

后端：

- 新增 `deployments/postgres/migrations/V053__harness_external_config.sql`
- 新增 `services/agent_runtime/external.py`
- 修改 `services/api/database.py`
- 修改 `services/agent_runtime/harness.py`
- 修改 `services/api/routers/models.py`
- 修改 `services/api/routers/harnesses.py`
- 修改 `services/api/routers/agent.py`
- 修改 `services/api/execution_events.py`
- 修改 `contracts/json-schema/execution-run-event.v1.schema.json`
- 新增 `tests/test_external_harness.py`
- 重新生成 `contracts/openapi/ipx-api-v1.json`
- 同步 `services/identity-java/src/main/resources/db/migration/`

桌面：

- 修改 `desktop/src-tauri/src/workspace.rs`、`desktop/src-tauri/src/lib.rs`
- 修改 `desktop/src/workspace.ts`、`desktop/src/types.ts`、`desktop/src/views/workspace.ts`、`desktop/src/views/harnesses.ts`、`desktop/src/style.css`

文档：

- 更新 `docs/progress.md`

## 7. 测试与验证

后端自动化：

```bash
python3 -m pytest tests/test_external_harness.py tests/test_harnesses.py tests/test_run_events.py tests/test_run_permission_mode.py -q
python3 scripts/export_openapi.py --check
```

`tests/test_external_harness.py` 覆盖：

1. `ipx-jsonl` 成功：message/tool_call/tool_result/usage/final → 答案、步骤、`execution.answer.ready`、6 类新事件按序落库。
2. `ipx-jsonl` 返回 `error` → 502、Run `failed`、`execution.run.failed`。
3. 超时 → 504、Run `failed`、错误含“超时”。
4. ACP 成功：initialize/session/new/session/prompt + `session/update` + tool_call → 答案与步骤。
5. `read_only` + 外部 Harness → 400，且不创建 Run。
6. 非法 `config`（缺 command、native 带配置、坏 protocol）→ 422。

桌面：

```bash
cd desktop/src-tauri && cargo test
cd desktop && npm run typecheck && npm run build
```

Rust 单测覆盖：worktree 创建/列表/删除、越界路径与非法分支拒绝、检查点创建/列表/恢复（含未跟踪文件保留）。

## 8. 兼容性与回滚

- 新列有默认值 `{}`，旧 Harness 行为不变（native）。
- 事件与契约只新增枚举值，旧客户端忽略未知事件即可。
- 外部 Harness 失败不会破坏 Run 记录；错误事件与状态可回放。
- 回滚代码时 V053 列可保留；旧代码忽略该列。

## 9. 验收标准

1. 注册 `kind="external"` + `command=[python, fake.py]` 的 Harness，绑定 Agent 后可运行并得到答案；`/api/runs/{id}` 事件包含 `execution.harness.started`、`execution.message.created`、`execution.tool.started/succeeded`、`execution.usage.reported`、`execution.answer.ready`。
2. ACP 假 Harness 可按最小握手完成一次 Run。
3. 外部 Harness 超时/报错时 Run 状态为 `failed` 且错误可读。
4. Desktop 可创建 sibling Worktree、列出、删除；可创建检查点、看到隐藏 ref、恢复已跟踪文件且不删除未跟踪文件。
5. 后端目标测试、OpenAPI 检查、`cargo test`、`npm run typecheck`、`npm run build` 全部通过。

## 10. 需要的批准

请确认以上范围与设计，特别是：

- 外部 Harness 的 `read_only` 直接拒绝（400），不提供假的沙箱保证。
- 非 native kind 统一走外部执行器，`kind="acp"` 强制 ACP，其他 kind 由 `config.protocol` 决定。
- Worktree 路径限制在仓库父目录之内；检查点恢复保留未跟踪文件。
- 本轮不实现 webhook 触发、Harness 内联配置编辑与检查点删除。
