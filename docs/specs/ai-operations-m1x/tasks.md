# AI Operations M1x 实施任务

状态：已实现（自动化验证与桌面原生窗口手工验收均已通过）
规格：[spec.md](spec.md)

## T1 数据库与契约

- [x] 新增 `deployments/postgres/migrations/V049__run_permission_mode.sql`：
      `agent_runs.permission_mode`、`execution_runs.permission_mode`，默认 `default`，CHECK 三值
- [x] `bash scripts/sync_migrations.sh` 同步 Java 迁移目录
- [x] `services/api/database.py`：`REQUIRED_SCHEMA_VERSION = 49`
- [x] `python3 scripts/export_openapi.py` 重新生成 `contracts/openapi/ipx-api-v1.json`
- 验证：全新测试库应用迁移；`python3 scripts/export_openapi.py --check`

## T2 permission_mode 执行语义

- [x] `services/agent_runtime/approval_gate.py`：
      `needs_approval(risk_level, binding_requires_approval, permission_mode="default")`
- [x] `services/agent_runtime/execution.py`：
      `build_step_executor(..., permission_mode="default")`；`read_only` 拒绝非 LOW；
      审批调用传入模式
- [x] `services/api/routers/models.py`：`QueryRequest`、`AgentRunRequest` 增加
      `permission_mode: Literal[...] = "default"`
- [x] `services/api/routers/agent.py::execute_agent_run()`：
      读取/存储/恢复模式；`read_only` 收紧 policy；传给执行器；事件 payload 带模式
- [x] `services/api/execution_events.py`：
      `append_run_event`/`ensure_execution_run` 增加 `kind`、`permission_mode`；
      `map_event` 支持 `run_kind`
- [x] `services/api/routers/runs.py`：`_run_view` 与详情返回 `permission_mode`
- [x] `tests/test_run_permission_mode.py`：`needs_approval` 三模式 + 运行存储/回读
- 验证：`python3 -m pytest tests/test_run_permission_mode.py tests/test_run_events.py -q`

## T3 收件箱

- [x] 新增 `services/api/routers/inbox.py`：`GET /api/inbox`
      （approval / question / failure，counts、kinds、limit、租户与管理员判定）
- [x] `services/api/routers/__init__.py` 注册 `inbox.router`
- [x] `tests/test_inbox.py`：三类事项、counts 不受过滤影响、跨租户不可见
- [x] Desktop `types.ts`：`InboxKind`/`InboxItem`/`InboxResponse`
- [x] Desktop `api.ts`：`api.inbox()`
- [x] 新增 `desktop/src/views/inbox.ts`：统计卡、过滤、批准/拒绝、查看运行
- [x] Desktop `main.ts`：`state.inbox`、30 秒刷新、审批后刷新、导航徽标
- [x] Desktop `style.css`：`.nav-badge`、`.inbox-*`
- 验证：`python3 -m pytest tests/test_inbox.py -q`；Desktop `npm run typecheck`

## T4 Team 事件、看板与 Replay

- [x] `services/api/execution_events.py`：
      支持 `kind='team'`；新增 team 事件映射与状态映射；`PERSISTED` 扩展
- [x] `services/agent_runtime/team.py::execute_team_run()`：
      接收 `run_id`、`emit`；开始/任务开始/任务结束/最终状态发送事件
- [x] `services/api/routers/team.py`：
      `POST /api/teams/{id}/runs` 传 `run_id` 与 `emit`；
      新增 `GET /api/team-runs/{run_id}/board`
- [x] `tests/test_team_events.py`：看板列/统计、租户隔离、Team 事件可回放
- [x] Desktop `types.ts`：`TeamSummary`/`TeamRunSummary`/`TeamTask`/`TeamBoard`
- [x] Desktop `api.ts`：`teams()`/`teamRuns()`/`teamBoard()`
- [x] 新增 `desktop/src/views/teams.ts`：Run 列表、四列看板、Replay 控件
- [x] Desktop `main.ts`：`state.teams`、选择 Run、回放播放状态
- [x] Desktop `router.ts`/`modes.ts`：Professional「执行」增加 Agent Team
- [x] Desktop `style.css`：`.board-*`、`.replay-*`
- 验证：`python3 -m pytest tests/test_team_events.py tests/test_run_events.py -q`

## T5 Model Providers

- [x] `services/api/routers/models.py`：四个请求模型（Provider/Profile 创建与更新）
- [x] 新增 `services/api/routers/model_providers.py`：
      Provider 列表/创建/更新/删除，Profile 创建/更新/删除；管理员写；
      `auth_ref` 环境变量名校验；409/404/403
- [x] `services/api/routers/__init__.py` 注册 `model_providers.router`
- [x] `tests/test_model_providers.py`：CRUD、普通用户 403、跨租户 404、非法 auth_ref 422
- [x] Desktop `types.ts`：`ModelProvider`/`ModelProfile`
- [x] Desktop `api.ts`：Provider/Profile 方法
- [x] 新增 `desktop/src/views/models.ts`：Provider 卡片、Profile 表格、内联表单
- [x] Desktop `main.ts`：`state.models`、加载与增删改
- [x] Desktop `router.ts`/`modes.ts`：Professional「配置」增加模型服务
- [x] Desktop `style.css`：`.model-provider-*`
- 验证：`python3 -m pytest tests/test_model_providers.py -q`；Desktop `npm run typecheck`

## T6 Desktop SSE 实时链路

- [x] `desktop/src/api.ts`：`streamRunEvents()`（fetch 流、SSE 解析、401 刷新、AbortSignal）
- [x] `desktop/src/main.ts`：
      `connectRunEvents()` / `stopRunEvents()`；游标续读；1s→8s 退避；
      连续两次失败降级 `refreshRunEvents()` 轮询；离开详情页关闭
- [x] `desktop/src/views/detail.ts`：连接状态、权限模式展示、事件去重展示
- [x] Desktop `types.ts`：`PermissionMode` 与连接状态类型
- [x] Desktop `views/chat.ts` + `main.ts`：权限模式选择器，持久化并随请求发送
- 验证：Desktop `npm run typecheck && npm run build`；手工断网重连无缺口

## T7 端到端验证与收尾

- [x] 更新 `docs/architecture/integration-pack/06-m1-delivery.md`：M1x 增量记录
- [x] `python3 -m pytest tests/test_run_permission_mode.py tests/test_inbox.py \
      tests/test_model_providers.py tests/test_team_events.py tests/test_run_events.py -q`
- [x] `python3 -m pytest tests/ -q`
- [x] `python3 scripts/validate_contracts.py`
- [x] `python3 scripts/export_openapi.py --check`
- [x] `cd desktop && npm run typecheck && npm run build`
- [x] 手工验收 5 项（见 spec.md §6）：原生窗口已验收运行详情权限模式与 6 条 SSE
      事件时间线、收件箱三类条目与徽标、Team 四列看板与 Replay、模型服务页面；
      只读模式审批行为与断线续读由自动化测试及续读/退避逻辑覆盖
