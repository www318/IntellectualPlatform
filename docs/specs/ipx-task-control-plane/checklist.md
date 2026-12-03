# 验收检查表：统一任务控制面与图表 Skill 产品化

- [x] 桌面、手机与 CLI 使用同一 `task_id == execution_runs.id` 与 `run_events.sequence` 游标。
- [x] `pause` 在未支持时返回 409 `unsupported_action`，且不修改状态。
- [x] `resume` 仅对 `waiting_approval` 生效，租约原子抢占，重复调用返回 `already_resuming`。
- [x] `cancel` 可重复调用，终态返回 `unchanged=true`。
- [x] `input` 只回答 `waiting_input` 追问，重复回答被拒绝。
- [x] `wait` 对终态立即返回，对运行中任务按超时返回 `timed_out=true`。
- [x] `preview` 展示 Agent、Harness、权限、工作区、预算与工具审批属性，且不创建记录。
- [x] workflow/team/collaboration/autonomy 只读，控制动作全部 409。
- [x] 每次定时触发产生独立 Run；`GET /api/autonomy/schedules/{id}/runs` 可查历史且租户隔离。
- [x] Diagram Skill 品牌 Profile 与 HTML/SVG 安全校验脚本已落地。
- [x] Artifact 发布支持可选 `run_id` 并校验 Run 可见性。
- [x] 目标 pytest 41 passed；OpenAPI 快照已更新；Desktop typecheck/build 通过。
- [x] 未引入 GPL-3.0 代码；Diagram Design 的 MIT 许可证与版权声明保持不变。
