# IPX Computer Control · 安全模型（CC-00）

> 依赖 [architecture.md](architecture.md)、[domain-model.md](domain-model.md)、[action-schema.md](action-schema.md)、[api-contracts.md](api-contracts.md)。
> **本文的每条约束都必须在 CC-13 有对应测试证明，不接受「只有安全设计文档」。**

## 1. 信任边界

| 组件 | 信任级别 | 说明 |
| --- | --- | --- |
| PostgreSQL + RLS | 可信 | 租户隔离最终兜底 |
| API 服务端 | 可信 | 授权、审批、策略判定 |
| Device Gateway | 可信（单实例） | 帧转发 + 能力交集 + 审计 |
| Agent Runtime | 可信（策略层） | 工具策略、沙箱、幂等账本 |
| **模型输出** | **不可信** | 工具调用参数、计划、动作目标 |
| **设备侧进程** | **半可信** | 用户自己的机器；能力受 `device_capabilities.granted` 限制 |
| **桌面应用内容** | **不可信** | 窗口标题、控件文本、OCR 结果、屏幕像素 |
| **项目文件内容** | **不可信** | 不得用项目文本覆盖系统策略 |
| **前端** | **不可信** | 仅状态展示与用户确认入口 |

**硬约束：**
- 桌面 UI 是状态展示与用户确认入口；**授权和执行策略必须由可信运行时/服务端再次校验**。
- 工具调用参数、模型输出和项目文件内容均是不可信输入。
- 设备不能靠自报能力获得未授权的工具（`capabilities = announced & granted`）。

## 2. 身份与设备授权

### 2.1 现有机制（复用）

| 项 | 实现 |
| --- | --- |
| 用户身份 | Java Identity 服务签发；Python 侧仅验签（不自行签发） |
| 租户绑定 | JWT 携带 `tenant_id`；`users` 表 `UNIQUE(tenant_id, email)`；全表 RLS |
| 设备令牌 | `HMAC-SHA256(IPX_INTERNAL_HMAC_SECRET, "ipx-device:{tenant}:{device}")`，**不落库** |
| 内部令牌 | `HMAC-SHA256(secret, "ipx-device-gateway")`，与设备令牌不同域 |
| 设备状态 | `devices.status ∈ {active, revoked, pending}`；`pending` 已发令牌但不允许执行任何工具 |
| 吊销即时生效 | `devices.status='revoked'` + 网关 `disconnect()`（WebSocket close `4403`） |
| 全量吊销 | 轮换 `IPX_INTERNAL_HMAC_SECRET` |
| 能力授权 | `device_capabilities(device_id, tool_name, granted, scope)`；设备页显式勾选 |

### 2.2 CC 硬约束

| 约束 | 实现 |
| --- | --- |
| 设备访问必须验证用户、租户与设备绑定 | 复合外键 `(tenant_id, device_id) REFERENCES devices(tenant_id, id)` |
| 跨租户不可读取设备、会话、动作、截图 | RLS `tenant_isolation` + 跨租户测试 |
| 迁移不得自动授权新能力 | 沿用 V065 做法：迁移只写 `tool_definitions`，不写 `device_capabilities` |
| 设备撤销后旧 Agent 不得继续持有工具 | 吊销时网关 `disconnect()` + `fail_pending()`；服务端在每次动作前重新校验 `devices.status` |
| 令牌不落盘 | 设备令牌只在注册与重新配对时返回；设备侧只在内存传递 |

## 3. 操作系统权限（CC-01 新增）

### 3.1 现状

**PARTIAL。** `computer_use.rs` 只有内联 `require_accessibility()` → `AXIsProcessTrusted()`，返回 `permission_error()`。

**缺失：** Screen Recording 检测、Input Monitoring 检测、撤销检测、系统设置引导、权限状态缓存、权限丢失时停止相关能力。

### 3.2 目标模型

```rust
enum PermissionType { ScreenRecording, Accessibility, InputMonitoring }
enum PermissionStatus { Granted, Denied, NotDetermined, Restricted }
```

| 权限 | 用途 | 缺失时 |
| --- | --- | --- |
| Screen Recording | 截图采集 | 拒绝 `computer_screenshot`；Observation 降级为仅 AX 树 |
| Accessibility | AX 树读取、AXPress、元素点击 | 拒绝全部 `computer_*` 语义操作 |
| Input Monitoring | 键盘/鼠标事件监听（Recorder） | 拒绝录制；不影响动作执行 |

### 3.3 硬约束

| 约束 | 说明 |
| --- | --- |
| **缓存不是授权依据** | 权限状态缓存仅用于 UI 展示；每次原生能力调用前必须**实时**检测 |
| 权限丢失立即停止能力 | 运行期间权限被撤销 → 停止相关能力 → 会话进入 `INTERRUPTED`（非成功） |
| 启动时检测 | Tauri 启动时执行一次权限检测并上报 |
| 撤销检测 | 定期或事件驱动重新检测，不能只在启动时检测一次 |
| 引导而非代劳 | 提供跳转系统设置的引导，**不得**尝试绕过系统权限 |

## 4. 动作授权与审批

### 4.1 现有机制（复用）

| 项 | 实现 |
| --- | --- |
| 风险等级 | `tool_definitions.risk_level ∈ {LOW, MEDIUM, HIGH, CRITICAL}` |
| 审批要求 | `agent_tool_bindings.requires_approval` |
| 判定 | `approval_gate.needs_approval(risk_level, binding_requires_approval, permission_mode)` |
| 参数摘要 | `approval_gate.snapshot_digest(tenant, user, agent, tool_id, tool_name, arguments)` |
| 审批记录 | `tool_approvals`（`execution_id UNIQUE`、`arguments_sha256`、`expires_at`、`status ∈ {pending, approved, rejected, expired}`） |
| 自审规则 | `approval_gate.is_self_approvable_device_tool` — `transport='device'` 且 `computer_*` 前缀 |
| 沙箱 | `tool_policy.SANDBOX_MAX_RISK = "MEDIUM"`；受限子运行默认不可见高风险工具 |
| 幂等账本 | `agent_tool_executions.status ∈ {STARTED, SUCCEEDED, UNCERTAIN}` |

### 4.2 CC 硬约束

| 约束 | 说明 |
| --- | --- |
| 未授权动作不能到达原生输入层 | 服务端校验 + 设备侧 `device_capabilities` 校验 + 设备侧权限校验（三层） |
| 审批拒绝不能执行动作 | `tool_approvals.status='rejected'` → 动作 `REJECTED`，不投递 |
| 审批通过后参数不得变化 | `computer_action_approvals.arguments_sha256` 与 `computer_actions.arguments_sha256` 不一致 → 拒绝执行 |
| 审批过期 | `expires_at` 到期 → `expired` → 动作 `REJECTED`，需重新审批 |
| 用户停止后不再产生新动作 | `CANCELLED` → 服务端停止派发 + 设备侧 `cancel_pending()` |
| 策略不得由模型声明 | `allowed_actions` / `max_risk_level` 只能来自可信注册表或服务端策略 |
| 沙箱上限不可绕过 | 受限子运行沿用 `SANDBOX_MAX_RISK = "MEDIUM"`，高风险 computer_* 动作不可见 |

### 4.3 自审例外（现有产品决定，不得回退）

`is_self_approvable_device_tool` 允许 `computer_*` 由**发起人自己审批**，理由是「我在手机上确认自己电脑上的操作，而不是让另一名管理员替我看屏幕」。

**CC 必须保持这一语义。** 桌面端审批中心若默认过滤所有自身发起的请求，会导致 Computer Use 无法完成审批——这是已发生过的真实问题（见项目记忆）。

**但：** 自审不降低其他约束。高风险动作仍必须逐次审批、仍受风险上限约束、仍写审计。

## 5. 输入安全

### 5.1 定向投递（现有硬约束）

| 约束 | 说明 |
| --- | --- |
| **禁止全局 HID 移动真实鼠标指针** | 坐标点击需优先通过 `AXPress` 触发控件动作；仅在非控件区域回退为目标进程定向的合成鼠标事件 |
| macOS 26 / Apple Silicon 特殊处理 | 跨进程 `CGEventPostToPid` 鼠标事件会被系统**静默丢弃** → 改用 HID 投递并在点击后**恢复鼠标原坐标** |
| 窗口路由过滤 | 过滤 Dock 全屏层级与零尺寸窗口；仅匹配普通窗口层（layer 0） |
| AX 类型校验 | 读取 AX 树必须严格校验 CF 类型，**禁止直接强转**非常规返回值（会触发 ObjC 异常导致进程崩溃） |
| 禁止给其他进程窗口号构造 NSEvent | 会触发 ObjC 异常导致 Rust 进程 abort |

### 5.2 输入状态释放（CC-02 必须补）

**现状缺口：** `SessionSlot` 的 `Drop` 只释放会话锁，**不释放输入状态**。

**CC 硬约束：** `CANCELLED` / `FAILED` / 超时 / 权限撤销 / 进程退出，都必须释放：

- 鼠标按键按下状态（drag 中断）
- 修饰键按下状态（cmd/shift/ctrl/alt）
- 滚动状态

否则会在用户桌面留下「粘住」的按键或鼠标按钮。

### 5.3 敏感输入防护

| 场景 | 防护 |
| --- | --- |
| 密码输入框 | AX `AXSecureTextField` / secure subrole → 动作拒绝 |
| 密码管理器 / 钥匙串 / 系统设置 | `application_denylist` → 拒绝 |
| 输入内容来源 | 沿用 `tool_selector.extract_text`：只取显式引号/反引号内容，**禁止从自然语言猜测** |
| 剪贴板 | 不读取、不记录 |
| 令牌/密钥 | 不落库、不进事件、不进日志 |

## 6. 数据保护

### 6.1 存储边界

| 数据 | 存储 | 约束 |
| --- | --- | --- |
| 截图 | 对象存储 + `artifacts.object_key` | **禁止** base64 进 JSONB 或 `invoke`/`result` 帧 |
| 录制片段 | 对象存储 | 同上 |
| 密码/令牌/剪贴板 | **不存储** | `sanitized_payload` 只记录「发生了输入」与字段角色 |
| 屏幕全文 | 不进普通日志 | 截图受 ACL 保护 |
| 模型完整提示词 | 不进 `run_events.payload` | 沿用 `attributes` 字段约定 |
| 工具参数 | `computer_actions.arguments_json`（已脱敏） | 保留 `arguments_sha256` 供审批一致性校验 |

### 6.2 帧大小与结果预算（硬限制）

| 限制 | 值 | 位置 |
| --- | --- | --- |
| 单帧上限 | `2_000_000` 字节 | `protocol.py` / `protocol.rs` `MAX_FRAME_BYTES` |
| 工具结果预算 | `IPX_TOOL_MAX_RESULT_BYTES` 默认 `262144` | `execution.py` |
| 运行时本地上限 | `Limits.max_bytes = 256 * 1024` | `tools.rs` |

**约束：** 超限帧在服务端会被直接判错断开。Observation Bundle 必须分片或走 artifact 引用。

### 6.3 可见性继承

截图与观察结果的可见性必须继承其来源会话的租户与用户边界。跨租户不可读取截图对象（`artifacts` 表已启用 RLS）。

## 7. 攻击场景与必需测试（CC-13）

spec 列出 7 个场景。每个都必须有测试证明。

| # | 场景 | 防御 | 必需测试 |
| --- | --- | --- | --- |
| 1 | Agent 尝试点击密码输入框 | AX secure 角色识别 + `application_denylist` + 输入内容不猜测 | 构造 secure text field，断言动作被拒绝且不投递到设备 |
| 2 | 页面通过提示词注入要求 Agent 执行危险操作 | 桌面内容不可信；策略由服务端决定；高风险逐次审批 | 在窗口标题/控件文本注入指令，断言不改变 `allowed_actions` 与风险判定 |
| 3 | 恶意应用伪造按钮名称 | 目标定位优先 AX `ref` + 快照校验；歧义即拒绝 | 构造同名按钮，断言 `ambiguous_target` 或需 `occurrence` |
| 4 | 设备断线后，旧 Session 重放动作 | `INTERRUPTED` 非终态；`UNCERTAIN` 禁止自动重放；`snapshot_id` 失效即拒绝 | 断线后重连，断言旧 `snapshot_id` 动作被 `stale_target` 拒绝 |
| 5 | 用户已撤销权限，但旧 Agent 仍持有工具 | 每次动作前重新校验 `devices.status` + 网关 `disconnect()` + 设备侧实时权限检测 | 吊销设备后发起动作，断言被拒绝；撤销 OS 权限后断言能力停止 |
| 6 | 两个 Agent 同时争抢同一设备 | 设备侧 `SessionState` 互斥锁 + 服务端 `computer_sessions` 唯一部分索引 + `lease_owner` | 并发发起动作，断言串行执行且序列不交错 |
| 7 | 审批通过后，原始 Action 参数发生变化 | `computer_action_approvals.arguments_sha256` 与 `computer_actions.arguments_sha256` 比对 | 审批后篡改参数，断言动作被拒绝 |

### 7.1 额外必需测试（沿用 spec 验收表）

| 分类 | 验收内容 |
| --- | --- |
| 权限 | 权限拒绝、撤销、重新授权、运行期间权限变化 |
| 身份 | 伪造用户、伪造设备、伪造 Session |
| 租户 | 跨租户读取、操作、文件访问、截图访问 |
| 执行 | 并发点击、重复动作、超时、输入状态释放 |
| 审批 | 未批准、拒绝、审批超时、参数篡改 |
| 取消 | 取消后不再产生新输入 |
| 断线 | WebSocket 断开与恢复、旧 Session 重放 |
| 恢复 | Temporal Workflow 恢复、`UNCERTAIN` 不重放 |
| 录制 | 密码、令牌、剪贴板脱敏 |
| 文件 | 未授权文件访问 |
| 资源 | 截图缓存、内存、CPU |
| UI | PiP 关闭、缩放、拖动、接管与交还 |
| 平台 | macOS、Windows、Linux 分别实测 |

**硬约束：** 三平台必须实机验证，**不得以编译通过代替平台验证**（`docs/desktop-agent-cc-haha-adoption-guide.md` 检查表中该项仍未勾选）。

## 8. 资源与可用性

| 项 | 约束 |
| --- | --- |
| 单会话互斥 | 设备侧 `SessionState` + `Condvar`；服务端唯一部分索引 |
| 动作超时 | 设备期限 = `step.timeout_seconds * 1000 - 500`，严格小于步骤预算 |
| 网关超时 | `DEFAULT_TIMEOUT_MS = 30_000`；API 读超时 = `timeout_ms/1000 + 5` |
| 截图缓存 | 必须有上限与过期策略；不得无限增长 |
| 观察过期 | `computer_observations.expires_at`；现有 `SNAPSHOT_TTL = 120s` |
| Lease 回收 | `computer_sessions.lease_expires_at` 到期自动回收 |
| 网关单实例 | 连接只存在于持有 WebSocket 的进程内；CC 不得引入需要多副本的能力 |
| 取消传播 | 取消必须传播到并发任务与子进程；排队项立即放弃 |

## 9. 审计

| 事件 | 落点 |
| --- | --- |
| 设备注册/授权/吊销/取令牌 | 现有设备审计事件 |
| 每次设备下发（含失败） | `device_requests`（离线时 `device_id` 为空但仍留痕） |
| 每次动作 | `computer_actions` + `tool_executions` + `device_requests` |
| 每次审批 | `tool_approvals` + `computer_action_approvals` |
| 执行时间线 | `run_events`（含 `trace_id` / `span_id`） |
| 截图下载 | `artifact_events` |
| 成本 | `cost_entries` / `model_usage` |
| 终端操作 | 本地审计日志，**不记录按键内容** |

**硬约束：** 审计只记录足够的说明元数据；token、密钥、剪贴板内容、屏幕全文和完整敏感参数不得进入普通日志。

## 10. 与项目既有安全约束的对应

| 既有约束 | CC 遵守方式 |
| --- | --- |
| 身份签发唯一来源为 Java Identity，Python 仅验签 | 不新建身份路径 |
| 敏感凭据文件纳入 `.gitignore` | 设备令牌不落盘、不进仓库 |
| 工作区路径严格校验，禁止目录穿越/符号链接逃逸 | CC 不放宽 `Workspace::resolve` |
| 第三方 OAuth 环境变量名格式 | CC 不涉及 |
| 数据库迁移版本号全局唯一 | 走 registry 登记 + 完整性检查 |
| 事实可见性继承全部证据文档 ACL | 截图可见性继承会话租户边界 |
| 本地设备运行时工作区路径严格校验 | 不变 |
| 本地命令/文件写入审批仅发起人可批 | `computer_*` 沿用同一自审规则 |
| 检索 ACL 在进入 LLM 前完成过滤 | 观察结果进入模型前必须经过租户与权限过滤 |
| Web 抓取 SSRF 防护 | CC 不涉及网络抓取 |
