# 实施任务：统一任务控制面与图表 Skill 产品化

关联规格：`docs/specs/ipx-task-control-plane/spec.md`

## 阶段 0：准备与基线

- [x] 0.1 确认 `python3 -m pytest tests/test_schema_version.py` 当前因 `REQUIRED_SCHEMA_VERSION=81` 落后而失败，记录基线。
- [x] 0.2 备份/记录 `git status`，不 reset 任何既有未提交改动。
- [x] 0.3 确认测试数据库 `postgresql://ipx:change-this-local-password@127.0.0.1:55432/ipx_test` 可用；不可用则记录跳过原因。

## 阶段 1：统一任务控制 API（核心）

- [x] 1.1 新增 `services/api/routers/task_control.py`
  - 快照构造函数：`_task_view(db, auth, row)`、`_actions(kind, status)`。
  - `POST /api/task-control/preview`（无副作用）。
  - `POST /api/task-control/tasks`（仅 agent，委托 `agent.create_agent_run`）。
  - `GET /api/task-control/tasks`（owner/device/schedule/parent/kind/status/before）。
  - `GET /api/task-control/tasks/{id}`（agent 明细、children、artifacts、pending question/approval、usage）。
  - `GET /api/task-control/tasks/{id}/events`（复用 `runs._events_page`，返回 `sse_url`）。
  - `POST .../pause` → 409 `unsupported_action`。
  - `POST .../resume` → 仅 waiting_approval，租约原子抢占 + `BackgroundTasks`。
  - `POST .../cancel` → 幂等封装 `agent.cancel_agent_run`。
  - `POST .../input` → 委托 `agent.answer_agent_question`。
  - `POST .../wait` → 0.5s 轮询终态，1–300s 超时。
- [x] 1.2 在 `services/api/routers/__init__.py` 注册 `task_control.router`。
- [x] 1.3 在 `services/api/routers/models.py` 增加任务控制请求模型；`AgentRunRequest` 增加 `schedule_id`。
- [x] 1.4 错误统一为 `{"code","action","kind","reason","supported"}`；全部动作写 `audit()`，accepted 动作写 `append_run_event()`。

## 阶段 2：定时任务历史

- [x] 2.1 新增 `V084__task_control_and_schedule_history.sql`（`agent_runs.schedule_id`、`execution_runs.schedule_id`、部分索引）。
- [x] 2.2 `services/api/database.py` 设 `REQUIRED_SCHEMA_VERSION = 84`。
- [x] 2.3 `scripts/sync_migrations.sh` 同步 Java 迁移副本。
- [x] 2.4 `ensure_execution_run()` / `execute_agent_run()` / `create_agent_run()` 写入 `schedule_id`。
- [x] 2.5 `services/autonomy/worker.py::dispatch()` 请求体携带 `schedule_id`。
- [x] 2.6 `services/api/routers/autonomy.py` 新增 `GET /api/autonomy/schedules/{id}/runs`（租户隔离 + `before` 游标）。

## 阶段 3：CLI

- [x] 3.1 新增 `cli/__init__.py`、`cli/ipx.py`（标准库 urllib）。
- [x] 3.2 `pyproject.toml` 增加 `[project.scripts] ipx = "cli.ipx:main"`。
- [x] 3.3 实现 `task list/show/events/wait/cancel`、`--json`、`--api`、`--token`、退出码 0/1/3。
- [x] 3.4 手工验证 409 时打印 `detail.reason`。

## 阶段 4：Diagram Skill 产品化

- [x] 4.1 新增 `skills/diagram-design/assets/ipx-brand.json`。
- [x] 4.2 更新 `skills/diagram-design/SKILL.md`：品牌 Profile、语义色、节点上限、生成后校验、不虚构目视检查。
- [x] 4.3 新增 `scripts/validate_diagram_html.py`：禁止脚本/外链/事件属性/外链 CSS，警告缺 title/desc。
- [x] 4.4 `artifacts.py` 发布与版本接口增加可选 `run_id` 并校验 Run 可见性。
- [x] 4.5 `store.list_artifacts()` 与 `GET /api/artifacts` 增加 `run_id` 过滤。

## 阶段 5：桌面与手机控制

- [x] 5.1 `desktop/src/app/api.ts` 增加任务控制类型与 7 个请求函数。
- [x] 5.2 `RunDetailPage.tsx` 按 `actions` 渲染取消/恢复/回答追问；pause 只显示原因；断线按 `next_sequence` 续订。
- [x] 5.3 `TasksPage.tsx` 新增“运行任务”区块：父任务 + 按需展开子任务、查看详情、取消。
- [x] 5.4 确认 `/phone` 复用同一 `RunDetailPage`，不新增重复状态与任务 ID。

## 阶段 6：测试、契约与文档

- [x] 6.1 新增 `tests/test_task_control.py`（规格第 10 节 10 个用例）。
- [x] 6.2 新增 `tests/test_diagram_html_validation.py`（无数据库可运行）。
- [x] 6.3 扩展 `tests/test_autonomy.py`（`schedule_id` 派发与历史查询）。
- [x] 6.4 运行目标 pytest、`IPX_UNIT_ONLY=1` 图表测试。
- [x] 6.5 `python3 scripts/export_openapi.py --check`，必要时重新生成。
- [x] 6.6 `cd desktop && npm run typecheck && npm run build`。
- [x] 6.7 更新 `docs/progress.md`。

## 完成标准

- [x] 全部阶段验收项见规格第 12 节。
- [x] 无新增未解释的 500；不支持的动作全部是可读的 409。
- [x] 不引入 GPL-3.0 代码；Diagram Design 的 MIT 许可证与版权声明保持不变。
