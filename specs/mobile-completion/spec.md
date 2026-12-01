# 手机端收尾与 Push 通知 — 实施规格

- 状态：待审批
- 日期：2026-11-30
- 范围：Expo 手机端核心体验收尾 + 推送通知闭环
- 明确排除：回答 Agent 提问（需要执行引擎 pause/resume，单独排期）

## 1. 目标

1. 会话可靠：access token 过期时自动用 refresh token 续期，刷新失败才退出登录；退出登录真正吊销 refresh token。
2. 体验完整：补齐「我的」页、矢量图标、统一设计令牌、所有列表/详情页的 loading/error/retry/空态、回到前台自动刷新。
3. 推送闭环：设备注册、审批创建与运行失败触发、去重、点击通知直达详情。默认关闭，不绑定任何外部平台凭证。

## 2. 现状结论（已核实）

| 位置 | 问题 |
| --- | --- |
| `mobile/src/lib/api.ts` | 任意 401 直接触发 `unauthorizedHandler`，没有 refresh；`tokenStore` 已保存 refreshToken |
| `mobile/src/lib/auth.tsx` | 启动只恢复 token 不恢复 user；`signOut` 不调用服务端；没有「我的」页入口 |
| Python `routers/auth.py` | 没有 `/api/auth/logout`；Java `AuthController` 已有 `POST /api/v1/auth/logout` |
| `routers/agent.py` | `/api/tool-approvals` 仅列表接口，审批页靠扫描最多 500 条记录 |
| 推送 | 无设备表、无 provider、无触发点 |
| UI | tab 使用 emoji；标题 28px/800；硬编码颜色；错误被吞成空列表；运行详情无初始 loading/错误重试 |
| 依赖 | 未安装 `expo-notifications`、`@expo/vector-icons` |
| 设计令牌 | 单一源为 `packages/design-tokens/tokens.css`，手机端色板与之偏离 |

审批插入点：`services/agent_runtime/execution.py:81`、`services/api/routers/mcp.py:297`。
运行终态写入点：`services/api/execution_events.py:456`（`index_status` 为 `failed` 时）。

## 3. 关键决策

- **D1 单飞刷新**：`api.ts` 内维护唯一 `refreshPromise`；401 时最多重试原请求一次；刷新失败清空本地会话并触发退出，不递归调用自身。
- **D2 退出语义**：`signOut` 先调用 `/auth/logout` 吊销 refresh token（失败不阻塞），再注销推送设备、清空 SecureStore 与内存状态。
- **D3 设计语言**：手机端浅色色板对齐 `packages/design-tokens/tokens.css`；新增 `Radius`、`Type`；标题 22px/600；图标使用 Ionicons；禁止 emoji。
- **D4 Push provider 抽象**：`noop` 为默认；仅当 `IPX_PUSH_PROVIDER=expo` 时通过 Expo Push API 发送。APNs/FCM 原始 token 可注册但不发送，等待后续 provider。任何推送失败都不得影响审批/运行主流程。
- **D5 去重**：`mobile_push_deliveries` 唯一键 `(tenant_id,user_id,kind,subject_id)`；先占位再发送，无重试队列。
- **D6 推送开关**：本地默认关闭并持久化；开启时请求系统权限，拒绝则保持关闭并提示；退出登录自动注销设备。
- **D7 审批详情**：新增 `GET /api/tool-approvals/{id}`，详情页不再拉全量列表。

## 4. 详细变更

### 4.1 设计令牌与共用组件

**`mobile/src/constants/theme.ts`**

- `Colors.light` 改为共享令牌值：
  - `text #101828`、`textSecondary #667085`、`background #F5F6F8`、`backgroundElement #FFFFFF`、`backgroundSelected #EEF4FF`、`border #E4E7EC`
  - `tint #2563EB`、`success #067647`、`danger #B42318`、`warning #B54708`
  - 新增柔色：`tintSoft #EEF4FF`、`successSoft #ECFDF3`、`dangerSoft #FEF3F2`、`warningSoft #FFFAEB`
- `Colors.dark` 使用同一中性色阶的深色版本（背景 `#0C111D`、卡片 `#161B26`、边框 `#333741`、文字 `#F9FAFB`、次要文字 `#98A2B3`）。
- 新增：
  ```ts
  export const Radius = { xs: 4, sm: 6, md: 8, lg: 10 } as const;
  export const Type = {
    screenTitle: { fontSize: 22, fontWeight: '600' as const, letterSpacing: -0.2 },
    sectionTitle: { fontSize: 15, fontWeight: '600' as const },
    body: { fontSize: 15, lineHeight: 22 },
    secondary: { fontSize: 13, lineHeight: 19 },
    caption: { fontSize: 12, lineHeight: 16 },
  } as const;
  export function toneColors(colors, tone: Tone): { fg: string; bg: string };
  ```
- `Spacing` 对齐令牌：`one 4 / two 8 / three 12 / four 16 / five 20 / six 24 / eight 32 / ten 40 / twelve 48 / sixteen 64`（保留 `half: 2`）。

**新增 `mobile/src/components/state-view.tsx`**

- `StateView({ kind: 'loading' | 'error' | 'empty', message?, onRetry? })`
- loading 显示 `ActivityIndicator`；error 显示文案 +「重试」按钮；empty 显示次要文案。
- 统一用于待办、运行、派任务、运行详情、审批详情、我的。

**新增 `mobile/src/components/badge.tsx`**

- `Badge({ label, tone })`：柔色背景 + 同色文字，圆点可选；替代白字实色背景。

**新增 `mobile/src/components/screen-title.tsx`**

- `ScreenTitle({ title, meta? })`：22px/600 标题 + 右侧 12px 次要计数，供三个 tab 列表页复用。

**`mobile/src/components/screen-header.tsx`**

- 使用 `Type.sectionTitle`、`Ionicons name="chevron-back"` 替代 `‹ 返回` 文本；背景跟随主题。

### 4.2 会话与网络

**`mobile/src/lib/api.ts`**

- `anonymous` 集合增加 `/auth/refresh`、`/auth/logout`、`/auth/me` 之外保持原样。
- 请求流程：
  1. 第一次请求带当前 access token。
  2. 若 `401` 且非匿名且存在 `refreshToken`：等待单飞 `refreshAccessToken()`。
  3. 刷新成功则用新 token 重试一次；重试仍 `401` 或刷新失败 → `unauthorizedHandler()`。
  4. 刷新请求本身通过裸 `fetch` 调用 `${API_BASE}/auth/refresh`，不进入 `request()`，避免递归。
- `refreshAccessToken()`：成功后 `tokenStore.save({token, refreshToken, tenantSlug})`；失败 `tokenStore.clear()` 并返回 `null`。
- 新增方法：
  - `me(): Promise<User>` → `GET /auth/me`
  - `logout(refreshToken?: string): Promise<void>` → `POST /auth/logout`
  - `toolApproval(id): Promise<ToolApproval>` → `GET /tool-approvals/{id}`
  - `registerPushDevice(input): Promise<{ id: string }>` → `POST /push/devices`
  - `unregisterPushDevice(token): Promise<void>` → `DELETE /push/devices`，body `{ token }`

**`mobile/src/lib/auth.tsx`**

- 启动：读取 token；若有 token 则调用 `api.me()` 恢复 `user`。网络失败保留 token 并允许「我的」页重试；401 由统一处理器退出。
- 新增 `refreshUser(): Promise<void>`。
- `signOut()`：取 `refreshToken` → `api.logout(refreshToken)`（try/catch 忽略失败）→ `unregisterPush()`（尽力）→ `tokenStore.clear()` → 清空 token/user。
- `onUnauthorized` 绑定内部 `clearLocalSession()`（不再调用服务端，避免 401 循环）。

**新增 `mobile/src/lib/push.ts`**

- SecureStore 键 `ipx_push_enabled`（带内存回退，模式同 `token-store.ts`）。
- `isPushEnabled()` / `setPushEnabled()` / `registerPush()` / `unregisterPush()` / `syncPushPreference(enabled)`。
- `registerPush()`：仅真机；检查/请求通知权限；有 `projectId` 时取 Expo token（provider `expo`），否则取原始设备 token（iOS `apns` / Android `fcm`）；调用 `api.registerPushDevice`。
- 任何失败返回 `{ ok: false, reason }`，不抛出到 UI 之外。

### 4.3 页面

**`mobile/src/app/(tabs)/_layout.tsx`**

- 四个 tab：待办（`checkbox-outline`）、运行（`pulse-outline`）、派任务（`create-outline`）、我的（`person-outline`），聚焦时用实心变体。
- `loading` 时显示居中加载，不闪登录页。
- tab bar 使用主题色与 `border`，去掉 emoji。

**`mobile/src/app/(tabs)/index.tsx`（待办）**

- 状态：`data / loading / error / refreshing`；首次加载失败显示 `StateView error` + 重试；有数据时刷新失败在列表上方显示一行错误。
- `useFocusEffect` 每次回到页面静默刷新（有数据不整页 loading）。
- 头部 `ScreenTitle title="待办" meta={`${counts.total} 项`}`。
- 卡片使用 `Badge`，圆角 `Radius.lg`，不再 28px 标题。

**`mobile/src/app/(tabs)/runs.tsx`（运行）**

- 同样的加载/错误/重试/空态与聚焦刷新；状态用 `Badge`；空态「还没有任务」。

**`mobile/src/app/(tabs)/new.tsx`（派任务）**

- 知识库加载有 loading/error/retry；加载成功后默认选中第一个。
- 提交错误保留在表单内；成功后 `router.replace` 到运行详情。
- 输入框/按钮使用 `Radius.md`、`Type.body`。

**`mobile/src/app/(tabs)/me.tsx`（新增「我的」）**

- 展示：显示名 + 邮箱、租户 slug、API 地址、App 版本（`Constants.expoConfig?.version`）。
- 「刷新账号信息」调用 `refreshUser`，失败显示错误与重试。
- 「推送通知」`Switch`：开启 → `setPushEnabled(true)` + `registerPush()`；失败回滚开关并提示。关闭 → `unregisterPush()`。
- 「退出登录」二次确认（Alert），执行 `signOut()` 后 `router.replace('/login')`。

**`mobile/src/app/run/[id].tsx`（运行详情）**

- 首次加载 `executionRun`：loading / error + 重试；事件轮询失败显示错误并可重试。
- 事件按 `event_id` 去重后追加，避免轮询重复。
- 状态卡展示：状态、耗时（`started_at`→`completed_at`/当前）、总 tokens、成本。
- 自动滚动到最新事件；`terminal` 变为 true 后重新拉取运行详情以获取 answer/error。
- `waiting_approval` 时显示提示「在待办中处理审批」并提供跳转按钮。
- 答案块与错误块分别展示；无事件时显示「等待事件…」。

**`mobile/src/app/approval/[id].tsx`（审批详情）**

- 改用 `api.toolApproval(id)`，loading / 404 / error + 重试。
- 展示工具名、请求人邮箱、风险 `Badge`、到期时间、参数 JSON。
- 已不再 pending 时隐藏审批按钮并显示当前状态；`run_id` 存在时提供「查看运行」。
- 决策失败保留错误；成功后返回上一页。

**`mobile/src/app/login.tsx` / `pair.tsx` / `scan.tsx`**

- 仅替换令牌、圆角与颜色；交互逻辑不变；扫码页保留相机遮罩的固定白色（相机场景）。

**`mobile/src/lib/format.ts`**

- 新增 `formatDuration(startISO, endISO?)`、`formatCost(usd)`、`formatTokens(n)`、`approvalStatusLabel(status)`。
- 状态/事件标签保持中文，未知值不直接回显英文原始状态。

### 4.4 后端

**新增 `deployments/postgres/migrations/V062__mobile_push_devices.sql`**

```sql
-- 手机推送设备与投递去重。运行时角色只通过 RLS 访问租户数据。
CREATE TABLE mobile_push_devices (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL,
 platform TEXT NOT NULL CHECK (platform IN ('ios','android')),
 provider TEXT NOT NULL DEFAULT 'expo' CHECK (provider IN ('expo','apns','fcm')),
 token TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 revoked_at TIMESTAMPTZ,
 FOREIGN KEY(tenant_id,user_id) REFERENCES users(tenant_id,id) ON DELETE CASCADE,
 UNIQUE(platform, token)
);
CREATE INDEX idx_mobile_push_devices_user
 ON mobile_push_devices(tenant_id,user_id) WHERE revoked_at IS NULL;
ALTER TABLE mobile_push_devices ENABLE ROW LEVEL SECURITY;
ALTER TABLE mobile_push_devices FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON mobile_push_devices
 USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON mobile_push_devices TO ipx_app;

CREATE TABLE mobile_push_deliveries (
 id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
 user_id UUID NOT NULL,
 kind TEXT NOT NULL CHECK (kind IN ('approval','run_failed')),
 subject_id UUID NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 UNIQUE(tenant_id,user_id,kind,subject_id)
);
ALTER TABLE mobile_push_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE mobile_push_deliveries FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON mobile_push_deliveries
 USING (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid)
 WITH CHECK (tenant_id=nullif(current_setting('app.tenant_id',true),'')::uuid);
GRANT SELECT, INSERT, UPDATE, DELETE ON mobile_push_deliveries TO ipx_app;
```

**新增 `services/api/push.py`**

- `PushMessage` dataclass：`token, title, body, data`。
- `NoopProvider.send()` 直接返回；`ExpoProvider.send()` 过滤 `expo` token，POST `https://exp.host/--/api/v2/push/send`，超时 5s，可选 `IPX_PUSH_ACCESS_TOKEN` Bearer。
- `provider_from_env()`：`IPX_PUSH_PROVIDER` 默认为 `noop`，仅 `expo` 启用发送。
- `notify_approval_created(db, *, tenant_id, user_id, approval_id, tool_name, risk_level=None)`
- `notify_run_failed(db, *, tenant_id, user_id, run_id, title, error=None)`
- 流程：provider 为 noop 直接返回；`set_tenant_context(db, tenant_id)`；查询未撤销设备；插入去重行并 commit（冲突即返回）；发送；所有异常捕获并记录日志，绝不冒泡。
- 数据负载：
  - 审批：`{kind:"approval", id:<approval_id>}`，标题「有工具调用等待审批」，正文 `"{tool_name} · 风险 {risk}"`。
  - 失败：`{kind:"run", id:<run_id>}`，标题「任务运行失败」，正文为错误摘要（截断 120 字）。

**新增 `services/api/routers/push.py`**

- `POST /api/push/devices`（201）：认证用户注册/更新设备。
  - body `{ token: 16..512, platform: 'ios'|'android', provider: 'expo'|'apns'|'fcm' = 'expo' }`
  - `INSERT ... ON CONFLICT(platform, token) DO UPDATE SET tenant_id, user_id, provider, updated_at=now(), revoked_at=NULL`
  - 返回 `{ id, platform, provider }`
- `DELETE /api/push/devices`（204）：body `{ token }`，删除当前用户、当前租户下该 token。
- 模型加入 `services/api/routers/models.py`：`PushDeviceRequest`、`PushDeviceTokenRequest`、`LogoutRequest { refresh_token?: str }`。

**`services/api/routers/__init__.py`**

- 导入 `push` 并把 `push.router` 加入 `ROUTERS`。

**`services/api/identity.py`**

- 新增 `logout(access_token, refresh_token=None)`：`POST /api/v1/auth/logout`，Header Bearer，body `{refreshToken}`（可为空）。

**`services/api/routers/auth.py`**

- 新增 `POST /api/auth/logout`（204）：`auth=Depends(current_user)`，取请求头 token 与可选 `refresh_token`，调用 `identity.logout`。

**`services/api/routers/agent.py`**

- 抽出 `_approval_payload(row)`，列表与详情共用；select 增加 `e.run_id,e.agent_id`。
- 新增 `GET /api/tool-approvals/{approval_id}`：`require_admin`，按 `tenant_id + id` 查询，404 不存在。

**触发接线**

- `services/agent_runtime/execution.py::open_tool_approval`：`db.commit()` 后调用 `notify_approval_created`（延迟导入，异常吞掉）。
- `services/api/routers/mcp.py`：审批 `commit` 后同样调用。
- `services/api/execution_events.py::append_run_event`：`db.commit()` 后若 `index_status == 'failed'` 且 `created_by` 存在，调用 `notify_run_failed`。
- `mark_execution_status(..., 'failed')` 为兜底路径，不额外触发（避免无用户上下文时误发）。

### 4.5 移动端通知接入

**`mobile/package.json`**

- 通过 `npx expo install expo-notifications @expo/vector-icons` 安装 SDK 58 兼容版本。

**`mobile/app.json`**

- `plugins` 增加 `"expo-notifications"`。
- 不写入任何推送凭证；无 `projectId` 时自动退回原始设备 token + noop provider。

**`mobile/src/app/_layout.tsx`**

- 设置通知前台展示行为：`shouldShowBanner: true, shouldShowList: true, shouldPlaySound: false, shouldSetBadge: false`。
- 新增 `NotificationBridge`（在 AuthProvider 内）：
  - `addNotificationResponseReceivedListener`：按 `data.kind` 跳转 `/approval/[id]` 或 `/run/[id]`。
  - 冷启动调用 `getLastNotificationResponseAsync()` 处理一次。
  - `Platform.OS === 'web'` 跳过。

## 5. API 契约

| 方法 | 路径 | 认证 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/auth/logout` | Bearer | 204，吊销 refresh token |
| GET | `/api/tool-approvals/{id}` | 管理员 | 单条审批详情，含 `run_id` |
| POST | `/api/push/devices` | Bearer | 201，注册/更新设备 |
| DELETE | `/api/push/devices` | Bearer | 204，注销设备 |

## 6. 验证

1. 迁移同步：`bash scripts/sync_migrations.sh`，确认 Java resources 中出现 V062。
2. 应用迁移：用此前 V060/V061 的 psql 方式执行 `deployments/postgres/migrations/V062__mobile_push_devices.sql`，确认 `\d mobile_push_devices` 与 RLS/GRANT 生效。
3. 后端：`python -m compileall -q services`；`pytest tests/test_inbox.py tests/test_run_events.py tests/test_request_models.py -q`。
4. 接口 E2E（dev API 8000）：
   - 登录取得 token；
   - `POST /api/push/devices` 注册 fake token，重复注册仍 201 且只有一行；
   - `DELETE /api/push/devices` 后行被删除；
   - 创建审批/失败运行时，默认 noop 不报错、不产生投递行。
5. 移动端：`cd mobile && npx tsc --noEmit`；`npx expo-doctor`。
6. 手工验证（Expo web/模拟器）：四个 tab、错误重试、退出登录、审批详情直达；通知点击跳转需 development build，真机送达需配置凭证，本环境不验证。

## 7. 风险与回滚

- 推送默认 noop，不会因缺少凭证影响登录、审批或运行。
- 新增表为前向迁移；回滚可 `DROP TABLE mobile_push_deliveries, mobile_push_devices;`。
- Expo Go 不支持远程推送，验证以 token 注册与深链逻辑为主。
- 手机端 API 地址仍为构建期配置，真机需指向局域网地址；本次不改部署方式。

## 8. 审批

以上为完整实施规格。批准后按 `tasks.md` 顺序执行。
