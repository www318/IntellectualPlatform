# 手机端收尾与 Push — 任务清单

> 依赖顺序执行。每项完成后运行局部检查，最后统一验证。

## T1 设计令牌与共用组件

- [x] `mobile/src/constants/theme.ts`：对齐共享色板，新增 `Radius`、`Type`、`toneColors`，调整 `Spacing`。
- [x] 新增 `mobile/src/components/state-view.tsx`、`badge.tsx`、`screen-title.tsx`。
- [x] `mobile/src/components/screen-header.tsx` 改用 Ionicons 与令牌。
- 完成标准：`npx tsc --noEmit` 通过；无 emoji、无 28px 标题、无硬编码状态色。

## T2 API 会话与 refresh

- [x] `mobile/src/lib/api.ts`：单飞 refresh、401 重试一次、刷新失败清会话。
- [x] 新增 `api.me`、`api.logout`、`api.toolApproval`、`api.registerPushDevice`、`api.unregisterPushDevice`。
- [x] `mobile/src/types.ts`：`ToolApproval` 增加 `run_id/agent_id/execution_status/execution_error/approver_email/resolved_at`；新增推送设备入参类型。
- 完成标准：refresh 请求不递归；并发 401 只触发一次刷新。

## T3 认证状态与「我的」

- [x] `mobile/src/lib/auth.tsx`：启动 `api.me()` 恢复用户、`refreshUser`、真实 `signOut`。
- [x] 新增 `mobile/src/app/(tabs)/me.tsx`：账号、租户、API 地址、版本、推送开关、退出登录。
- [x] `mobile/src/lib/push.ts`：偏好持久化、注册/注销、`syncPushPreference`。
- [x] `mobile/src/app/(tabs)/_layout.tsx`：四个 tab、Ionicons、加载态不闪登录页。
- [x] `mobile/app.json` + `package.json`：安装并配置 `expo-notifications`、`@expo/vector-icons`。
- 完成标准：退出后回到登录页；重启应用能恢复用户；推送开关默认关闭。

## T4 列表页收尾

- [x] `(tabs)/index.tsx`：加载/错误/重试/空态、聚焦刷新、`ScreenTitle`、`Badge`。
- [x] `(tabs)/runs.tsx`：同上。
- [x] `(tabs)/new.tsx`：知识库加载态与重试、默认选中首个、提交错误保留。
- 完成标准：断网时显示错误与重试，不再吞成空列表。

## T5 运行详情

- [x] `run/[id].tsx`：初始 loading/error/重试、事件去重、自动滚动、terminal 后重拉详情。
- [x] 展示状态、耗时、tokens、成本、answer、error；`waiting_approval` 提供跳转待办。
- 完成标准：轮询无重复事件；终态能显示结果或错误。

## T6 审批详情

- [x] 后端 `agent.py`：`GET /api/tool-approvals/{id}`，列表/详情共用序列化，增加 `run_id/agent_id`。
- [x] `approval/[id].tsx`：单项加载、loading/404/error、到期时间、风险、已处理状态、运行跳转。
- 完成标准：审批页不再请求全量列表；决策失败停留在当前页并提示。

## T7 Push 后端

- [x] 新增 `V062__mobile_push_devices.sql`（设备表 + 投递去重表 + RLS + GRANT）。
- [x] 运行 `bash scripts/sync_migrations.sh` 并应用迁移。
- [x] 新增 `services/api/push.py`（noop/expo provider、去重、通知函数）。
- [x] 新增 `services/api/routers/push.py` 并注册到 `routers/__init__.py`。
- [x] `models.py` 增加推送与 logout 请求模型。
- [x] `identity.py` + `routers/auth.py`：logout 代理。
- [x] 接线：`agent_runtime/execution.py`、`routers/mcp.py`、`execution_events.py`。
- 完成标准：默认 noop 下注册/注销正常；审批与失败触发不抛错；重复事件只发送一次。

## T8 通知点击与深链

- [x] `_layout.tsx`：前台展示行为、响应监听、冷启动响应处理、按 `kind` 跳转。
- [x] 登录成功后如偏好开启则 `registerPush()`；退出登录前 `unregisterPush()`。
- 完成标准：模拟通知响应可跳到审批/运行详情；web 端不报错。

## T9 统一验证

- [x] `cd mobile && npx tsc --noEmit`、`npx expo-doctor`。
- [x] `python -m compileall -q services`；`pytest tests/test_inbox.py tests/test_run_events.py tests/test_request_models.py -q`。
- [x] 接口 E2E：注册/重复注册/注销设备；logout 返回 204；审批详情 200/404。
- [x] 记录限制：真机推送送达需凭证与 development build，本环境不验证。
