# 外部 Harness 适配与桌面 Worktree/检查点实施任务

状态：已实现
规格：[spec.md](spec.md)

## T1 数据库与配置契约

- [x] 新增 `deployments/postgres/migrations/V053__harness_external_config.sql`：
      `harnesses.config_json JSONB NOT NULL DEFAULT '{}'::jsonb`
- [x] `bash scripts/sync_migrations.sh` 同步 Java 迁移目录
- [x] `services/api/database.py`：`REQUIRED_SCHEMA_VERSION = 53`
- [x] `services/api/routers/models.py`：`HarnessRequest.config`、`HarnessUpdateRequest.config`
- [x] `services/api/routers/harnesses.py`：`_validate_harness_config()`；
      创建/更新写 `config_json`；`_harness()` 返回 `config`
- [x] 验证：`python3 -m pytest tests/test_harnesses.py -q`；
      `python3 scripts/export_openapi.py --check`

## T2 Harness 解析与外部适配器

- [x] `services/agent_runtime/harness.py`：`HarnessConfig.config`；
      `resolve_harness()` 读取 `config_json`；`adapter_for(kind, config)`
- [x] 新增 `services/agent_runtime/external.py`：
      子进程环境白名单、2 MiB 单行上限、总超时、stderr 64 KiB、
      `ipx-jsonl` 事件循环、ACP 最小握手、权限请求一律 cancelled
- [x] 验证：模块可导入；`python3 -m pytest tests/test_agent_harness.py -q`

## T3 Agent Run 集成

- [x] `services/api/routers/agent.py::execute_agent_run()`：
      始终解析 Harness；外部 + `read_only` 400；native 才要求绑定工具；
      `queue_only` 后分支到 `_execute_external_run()`
- [x] 新增 `_execute_external_run()`：工作区、harness_started、步骤落库、
      assistant 消息、usage、audit/learning、answer/done、失败 502/504
- [x] 验证：`python3 -m pytest tests/test_external_harness.py -q`

## T4 统一事件与契约

- [x] `services/api/execution_events.py`：`PERSISTED` 与 `map_event` 支持
      `message`、`tool_call_started`、`tool_call_finished`、`usage`、`harness_started`
- [x] `contracts/json-schema/execution-run-event.v1.schema.json`：
      enum 增加 6 个 `execution.*` 事件
- [x] 验证：事件测试断言顺序与类型；`python3 scripts/export_openapi.py --check`

## T5 后端测试

- [x] 新增 `tests/test_external_harness.py`：
      ipx-jsonl 成功/失败/超时、ACP 成功、read_only 拒绝、非法 config 422
- [x] 验证：
      `python3 -m pytest tests/test_external_harness.py tests/test_harnesses.py tests/test_run_events.py tests/test_run_permission_mode.py -q`

## T6 Desktop Worktree 与检查点

- [x] `desktop/src-tauri/src/workspace.rs`：`GitWorktree`/`GitCheckpoint`、
      6 个命令实现、单测（创建/列表/删除、越界拒绝、检查点恢复）
- [x] `desktop/src-tauri/src/lib.rs`：注册 6 个命令
- [x] `desktop/src/workspace.ts`：类型与 invoke 封装
- [x] `desktop/src/views/workspace.ts`：Git 面板工作树/检查点区块、刷新与事件
- [x] `desktop/src/style.css`：工作树/检查点样式
- [x] `desktop/src/types.ts`、`desktop/src/views/harnesses.ts`：Harness `config`
      类型、创建表单 JSON 配置、卡片展示 protocol/command
- [x] 验证：`cd desktop/src-tauri && cargo test`；
      `cd desktop && npm run typecheck && npm run build`

## T7 文档与全量验收

- [x] `docs/progress.md` 记录 2026-11-30 外部 Harness、Worktree/检查点
- [x] `python3 scripts/export_openapi.py` 重新生成 OpenAPI 快照
- [x] 汇总验证命令全部通过，勾选本文件
