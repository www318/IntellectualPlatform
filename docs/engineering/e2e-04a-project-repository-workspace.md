# E2E-04a — Project Repository / Workspace Binding

> 基线：`origin/main` @ `000541c`（E2E-01 审计报告之后）。
> 本文记录项目 ↔ 代码仓库 ↔ 设备工作区的领域模型、API、安全约束、验证与受限项。
> 第一阶段不实现 Agent 自动改代码、不实现自动 Merge、不修改 Change Review 状态机。

## 1. 目标与边界

让 IPX 的 `Project` 真正代表一个代码项目：

- 一个项目绑定**一个**代码仓库身份（`project_repositories`）；
- 一个仓库可以绑定**多台设备**上的本地工作区（`project_workspaces`）；
- `Task → Agent Run / Team Run` 创建时继承项目的 repository / workspace 标识；
- Desktop 通过 Tauri 选择目录、检测 Git 根目录、远端、分支与工作区状态。

明确区分：

| 概念 | 含义 | 存储位置 |
| --- | --- | --- |
| Repository | 代码仓库的跨设备逻辑身份 | `project_repositories`，用规范化 remote URL 或本地路径哈希标识 |
| Workspace | 某台设备上经用户授权的本地目录 | `project_workspaces`，`local_path` / `git_root` 只属于该设备 |

不把 Mac 上的绝对路径当作跨设备共享的仓库身份；服务端也不接受未经 Tauri 校验的任意路径。

## 2. 领域模型

### 2.1 `project_repositories`

| 字段 | 说明 |
| --- | --- |
| `id` | UUID |
| `tenant_id` / `project_id` | 归属；`UNIQUE(tenant_id, project_id)` 保证一个项目一个仓库 |
| `provider` | 目前只允许 `local_git` |
| `repository_url` | 规范化远端 URL；纯本地仓库为空 |
| `repository_identity` | 跨设备身份：远端统一为小写 host + path（HTTPS/SSH transport-neutral）；无远端用 `local:<稳定路径哈希>` |
| `default_branch` | 默认分支，缺省 `main` |
| `status` | `active` |

### 2.2 `project_workspaces`

| 字段 | 说明 |
| --- | --- |
| `id` | UUID |
| `tenant_id` / `project_id` / `repository_id` | 逐级归属 |
| `device_id` | 已注册的 `devices.id`；API 拒绝随机、不存在或非 active 设备 |
| `local_path` | 用户选择的目录（Tauri canonicalize 后） |
| `git_root` | `git rev-parse --show-toplevel` 的真实根 |
| `branch` | 最近一次检测到的当前分支 |
| `status` | `active` / `missing` / `dirty` / `error` |
| `last_verified_at` | 最近一次校验时间 |

约束：`UNIQUE(tenant_id, project_id, device_id)`，同一设备重复绑定按 upsert 处理。

### 2.3 运行上下文

`execution_runs` 增加可空 `repository_id` / `workspace_id`（`project_id` / `task_id` 已存在）；
`agent_team_runs` 增加可空 `project_id` / `task_id` / `repository_id` / `workspace_id`：

- Agent Run：请求关联 `task_id` 时继承任务项目；显式项目必须与任务项目一致。请求必须指定执行设备，Workspace 只从同一设备解析；
- Team Run：采用同一任务项目解析；主运行、Supervisor Run 和子 Agent Run 继承相同项目、任务、仓库及工作区标识；
- 只保存标识，不复制路径；解除 Workspace 后历史运行仍可追溯。

## 3. 迁移与回滚

迁移：`deployments/postgres/migrations/V135__project_repository_workspace.sql`，
镜像到 `services/identity-java/src/main/resources/db/migration/`，
`services/api/database.py::REQUIRED_SCHEMA_VERSION` 提升到 `135`。

回滚方案（按依赖顺序）：

```sql
ALTER TABLE agent_team_runs DROP COLUMN IF EXISTS workspace_id;
ALTER TABLE agent_team_runs DROP COLUMN IF EXISTS repository_id;
ALTER TABLE agent_team_runs DROP COLUMN IF EXISTS task_id;
ALTER TABLE agent_team_runs DROP COLUMN IF EXISTS project_id;
DROP INDEX IF EXISTS idx_agent_team_runs_repository;
DROP INDEX IF EXISTS idx_execution_runs_repository;
ALTER TABLE execution_runs DROP COLUMN IF EXISTS workspace_id;
ALTER TABLE execution_runs DROP COLUMN IF EXISTS repository_id;
DROP TABLE IF EXISTS project_workspaces;
DROP TABLE IF EXISTS project_repositories;
-- Flyway 历史不可手工删除或改写；生产回退应发布经验证的前向回滚迁移，
-- 或按组织的数据库恢复流程恢复备份。
```

V135 之前的历史迁移不修改；回滚只在新版本发布前使用。

## 4. API 契约

全部端点都要求 Bearer Token，并在 SQL 中同时过滤 `tenant_id`。仓库写入要求 admin
或项目创建者；Workspace 写入同样受项目写权限约束。

| 方法 | 路径 | 说明 | 主要错误 |
| --- | --- | --- | --- |
| GET | `/api/projects/{id}/repository` | 读取仓库绑定 | 404 未绑定 / 项目不存在 |
| PUT | `/api/projects/{id}/repository` | 新建或更新绑定（幂等） | 403 / 404 / 422 / 409 |
| DELETE | `/api/projects/{id}/repository` | 解除仓库（级联工作区） | 403 / 404 |
| GET | `/api/projects/{id}/workspaces` | 列出设备工作区 | 404 |
| POST | `/api/projects/{id}/workspaces` | 绑定/更新当前设备 | 403 / 404 / 409 无仓库 / 422 |
| PATCH | `/api/projects/{id}/workspaces/{wid}` | 重新校验后回写分支/状态 | 403 / 404 / 422 |
| DELETE | `/api/projects/{id}/workspaces/{wid}` | 解除设备工作区 | 403 / 404 |

`PUT repository` 请求示例：

```json
{
  "provider": "local_git",
  "repository_url": "https://github.com/www318/IntellectualPlatform",
  "repository_identity": "github.com/www318/IntellectualPlatform",
  "default_branch": "main"
}
```

`POST workspaces` 请求示例：

```json
{
  "device_id": "2b7c…",
  "local_path": "/Users/me/IntellectualPlatform/desktop",
  "git_root": "/Users/me/IntellectualPlatform",
  "branch": "main",
  "status": "active"
}
```

## 5. 安全约束

| 约束 | 实现 |
| --- | --- |
| 租户隔离 | 两张新表启用并强制 RLS；所有 SQL 带 `tenant_id` |
| 逐级归属 | project → repository → workspace 每级都校验；跨项目/跨租户返回 404 |
| 数据库归属约束 | Workspace 复合外键同时约束 tenant、project、repository，跨项目组合无法落库 |
| 路径格式 | 仅接受绝对路径（POSIX 或 Windows 盘符）、拒绝 `..` 与 NUL、长度上限 4096 |
| 路径关系 | `local_path` 必须等于或位于 `git_root` 之下 |
| Symlink / 越界 | 由 Tauri `Workspace::open` 先 `canonicalize`，沿用既有越界单测 |
| 仓库一致性 | 桌面端与服务端都规范化远端 URL；HTTPS、SSH 对同一 host/path 使用相同身份 |
| 远端凭据 | Tauri 与 API 在持久化前去掉 URL userinfo、query 与 fragment，避免把 Git 凭据写进项目记录 |
| 不信任前端路径 | 目录只能通过 Tauri 文件选择获得；服务端不读取设备文件系统 |
| 幂等 | 仓库 PUT 与设备 Workspace POST 都可重复执行，不产生重复行 |

## 6. Desktop 交互

`ProjectsPage` 新增「代码仓库」区域：

1. 未绑定：显示「＋ 选择本地仓库」，仅在 Tauri 中可用；浏览器预览显示降级提示。
2. 选择目录后调用 `project_repository_inspect`，展示 Git 根、远端、当前分支、工作区是否干净，
   默认分支可编辑。
3. 确认后先 `PUT` 仓库，再 `POST` 当前设备 Workspace。
4. 已绑定：显示仓库身份与默认分支；可「绑定当前设备」「解除仓库」。
5. Workspace 表格展示设备、目录、分支、状态、最近校验；支持「校验」与「解除」。
6. 目录缺失时校验把状态写为 `missing`，不删除绑定。

Tauri 命令：`project_repository_inspect(path)`，返回
`{ local_path, git_root, repository_url, repository_identity, default_branch, current_branch, clean }`。
纯本地仓库的身份是 `local:<路径哈希>`，不把绝对路径发给服务端。

## 7. 上下文继承

- `services/api/project_context.py::resolve_project_run_context` 集中做归属校验；未指定设备时不推断 Workspace；
- `execute_agent_run` 会从 `task_id` 推导项目，校验显式项目，再将解析结果写入 `execution_runs`；
- `POST /api/teams/{id}/runs` 支持可选 `project_id` / `task_id` / `repository_id` / `workspace_id`；
  创建时写入 `agent_team_runs`，并向 Supervisor Run 与全部子 Agent Run 传递相同上下文；
- 未绑定仓库的项目保持原行为，`repository_id` / `workspace_id` 为 `NULL`。

## 8. 测试与验证

已执行：

```text
python3 -m pytest tests/test_project_repository_workspace.py -x -q
# 8 passed

cd desktop && npm run typecheck
# 通过

npx vitest run src/app/pages/ProjectsPage.test.tsx
# 1 passed

cd desktop/src-tauri && cargo test workspace::tests:: --lib
# 37 passed
```

测试覆盖：

- 仓库/工作区绑定、读取、校验、解绑完整往返；
- HTTPS / SSH 仓库身份一致，URL 凭据不进入持久化值；
- 数据库复合外键拒绝引用另一个项目的 Repository；
- 跨租户读写全部 404；
- 相对路径、`..`、`local_path` 越出 `git_root` 均 422；
- 运行上下文解析与 `execution_runs` 写入；不会自动选择其它设备的 Workspace。

数据库迁移已在本地 Compose 开发库执行：

```text
Flyway: Migrating schema "public" to version "135 - project repository workspace"
Successfully applied 1 migration ... now at version v135
```

## 9. 本轮未做 / 受限项

- 服务端无法验证设备本地路径是否真实存在；存在性、Git 损坏与 symlink 越界由 Tauri 检测，
  `missing` 状态由桌面端回写。
- Windows 路径只做格式与 `..` 校验，未做盘符大小写/UNC 归一化。
- 一个项目当前只允许一个仓库；多仓库属于后续需求，不在 04a 范围。
- `files_scope`、worktree↔Agent 绑定、Desktop 发起 Team Run、受控交付属于 E2E-04c / 04b / 05b。
- Git 状态不轮询；只在绑定与手动「校验」时更新。

## 10. 涉及文件

- `deployments/postgres/migrations/V135__project_repository_workspace.sql`
- `services/identity-java/src/main/resources/db/migration/V135__project_repository_workspace.sql`（镜像）
- `services/api/database.py`（`REQUIRED_SCHEMA_VERSION = 135`）
- `services/api/routers/models.py`（绑定请求模型）
- `services/api/routers/projects.py`（仓库/工作区 API）
- `services/api/project_context.py`（运行上下文解析）
- `services/api/execution_events.py`（运行索引记录 repository/workspace）
- `services/api/routers/agent.py`（Agent Run 继承）
- `services/api/routers/team.py` / `models.py`（Team Run 继承）
- `desktop/src-tauri/src/workspace/mod.rs` / `desktop/src-tauri/src/lib.rs`（仓库检测命令）
- `desktop/src/workspace.ts` / `desktop/src/types.ts`（桥接与类型）
- `desktop/src/app/pages/ProjectsPage.tsx`（仓库/工作区 UI）
- `desktop/src/enterprise.css`（少量布局样式）
- `tests/test_project_repository_workspace.py`
- `desktop/src/app/pages/ProjectsPage.test.tsx`
