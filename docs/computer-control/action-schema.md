# IPX Computer Control · Action Schema（CC-00）

> 依赖 [architecture.md](architecture.md)、[domain-model.md](domain-model.md)。
> 本文定义统一 Action Schema，并给出与**现有 7 个 `computer_*` 工具**的精确映射。
> 现有工具的 schema 来自 V065 / V067 / V068 / V085 迁移，是已上线契约，**不得随意改动**。

## 1. 现状：已上线的 7 个工具

来源：`deployments/postgres/migrations/V065__computer_use.sql`、`V067`、`V068`、`V085`。

| 工具 | risk_level | requires_approval | 关键参数 |
| --- | --- | --- | --- |
| `computer_list_windows` | LOW | false | `include_system` `limit(1..500)` |
| `computer_ui_tree` | MEDIUM | false | `pid` `window_index` `max_depth(1..10)` `max_nodes(1..600)` → 返回 `snapshot_id` `snapshot_generation` `snapshot_ttl_ms` |
| `computer_click` | HIGH | **true** | `snapshot_id` `ref` `x` `y` `button(left\|right)` `click_count(1..3)` `pid` `window_index` `role` `title` `description` `occurrence` |
| `computer_type` | HIGH | **true** | `snapshot_id` `ref` `text(1..4000)` `replace` |
| `computer_key` | HIGH | **true** | `snapshot_id` `keys(1..5)` |
| `computer_scroll` | HIGH | **true** | `snapshot_id` `ref` `x` `y` `dx(-200..200)` `dy(-200..200)` |
| `computer_focus_app` | HIGH（V067 提升） | **true**（V067 强制） | `pid` |

**V067 的关键决定：** `computer_focus_app` 从 MEDIUM 提升为 HIGH 并强制 `requires_approval=true`，理由是「切换前台窗口永远需要逐次审批」。CC 不得回退这一决定。

**V085 的关键决定：** `snapshot_id` 是**可选**参数。不传时保持原有行为（升级期兼容），只有显式携带快照的动作才受「失效即拒绝」约束。CC 保持这一兼容语义。

## 2. 统一 Action 枚举

spec 定义 10 个动作。现有实现覆盖 6 个，缺 4 个。

| Action | 现有工具 | 状态 | 备注 |
| --- | --- | --- | --- |
| `Screenshot` | — | **MISSING** | 无采集实现；CC-02/03 新增 |
| `Click` | `computer_click` | EXISTS | 含 `click_count` 1..3，右键 |
| `DoubleClick` | `computer_click` + `click_count=2` | EXISTS（以参数表达） | 不需要独立工具 |
| `Move` | — | **MISSING** | CC-02 新增 |
| `Drag` | — | **MISSING** | CC-02 新增 |
| `Scroll` | `computer_scroll` | EXISTS | — |
| `TypeText` | `computer_type` | EXISTS | — |
| `PressKey` | `computer_key` | EXISTS | — |
| `Wait` | — | **MISSING** | 服务端可实现（无需设备），或设备侧 sleep |
| `FocusWindow` | `computer_focus_app` | EXISTS | — |

**决策：`DoubleClick` 不新增工具**，继续用 `computer_click` + `click_count: 2`。理由：现有 schema 已支持 `click_count(1..3)`，新增工具会造成同一语义两条路径。

**决策：`Wait` 优先服务端实现**（Temporal 或编排器 sleep），不下发设备。理由：设备侧 sleep 会占用单会话互斥锁（`SessionState`），阻塞其他动作。

## 3. 新增工具（CC-02 / CC-03）

以下 4 个工具需要新增迁移登记到 `tool_definitions`（`transport='device'`）。

### 3.1 `computer_screenshot`

```json
{
  "type": "object",
  "properties": {
    "display_id": { "type": "string", "maxLength": 64 },
    "format": { "type": "string", "enum": ["png", "jpeg"] },
    "max_width": { "type": "integer", "minimum": 64, "maximum": 3840 },
    "quality": { "type": "integer", "minimum": 1, "maximum": 100 }
  },
  "additionalProperties": false
}
```

- `risk_level`: **MEDIUM**（读取屏幕内容，不产生输入）
- `requires_approval`: **false**（与 `computer_ui_tree` 一致：只读观察不打断流程）
- **返回**：`{ artifact_ref, width, height, scale_factor, coordinate_space, display_id, captured_at, sha256, size_bytes }`
- **硬约束：** **不得**在 `result` 帧内返回图像 base64。`MAX_FRAME_BYTES = 2_000_000`、`IPX_TOOL_MAX_RESULT_BYTES = 262144`。图像必须走对象存储，帧内只传引用。

### 3.2 `computer_move`

```json
{
  "type": "object",
  "properties": {
    "snapshot_id": { "type": "string", "maxLength": 64 },
    "x": { "type": "number" },
    "y": { "type": "number" },
    "pid": { "type": "integer", "minimum": 1 },
    "duration_ms": { "type": "integer", "minimum": 0, "maximum": 5000 }
  },
  "required": ["x", "y"],
  "additionalProperties": false
}
```

- `risk_level`: **MEDIUM**（移动指针不点击，但仍改变用户可见状态）
- `requires_approval`: **true**（与现有输入类工具一致）
- **实现约束（沿用现有硬约束）：** 必须使用**进程级定向投递**（`CGEventPostToPid` + `CGEventSetWindowLocation`），**禁止使用全局 HID 移动真实鼠标指针**。macOS 26 / Apple Silicon 下跨进程 `CGEventPostToPid` 鼠标事件会被系统静默丢弃，需改用 HID 投递并在动作后恢复鼠标原坐标（`current_pointer_location()` 已存在）。

### 3.3 `computer_drag`

```json
{
  "type": "object",
  "properties": {
    "snapshot_id": { "type": "string", "maxLength": 64 },
    "from_x": { "type": "number" },
    "from_y": { "type": "number" },
    "to_x": { "type": "number" },
    "to_y": { "type": "number" },
    "button": { "type": "string", "enum": ["left", "right"] },
    "pid": { "type": "integer", "minimum": 1 },
    "duration_ms": { "type": "integer", "minimum": 0, "maximum": 10000 }
  },
  "required": ["from_x", "from_y", "to_x", "to_y"],
  "additionalProperties": false
}
```

- `risk_level`: **HIGH**
- `requires_approval`: **true**
- **实现约束：** 必须在 `finally` 路径释放按键状态（`CANCELLED` / `FAILED` / 超时都要释放），否则会在用户桌面留下「粘住」的鼠标按键。

### 3.4 `computer_wait`

```json
{
  "type": "object",
  "properties": {
    "duration_ms": { "type": "integer", "minimum": 1, "maximum": 30000 },
    "until": {
      "type": "object",
      "properties": {
        "role": { "type": "string" },
        "title": { "type": "string" },
        "timeout_ms": { "type": "integer", "minimum": 1, "maximum": 30000 }
      },
      "additionalProperties": false
    }
  },
  "additionalProperties": false
}
```

- `risk_level`: **LOW**
- `requires_approval`: **false**
- **实现位置：服务端**。不下发设备，不占用设备侧单会话锁。
- **硬约束：** 必须可取消。`CANCELLED` 时立即返回，不得继续等待。

## 4. 统一 Action Schema（Python 侧）

`services/computer_control/domain/` 中定义，供 Planner / Executor / Validator / Recorder 共用。

```python
class ActionType(str, Enum):
    SCREENSHOT = "screenshot"
    CLICK = "click"
    DOUBLE_CLICK = "double_click"   # 归一化自 click + click_count=2
    MOVE = "move"
    DRAG = "drag"
    SCROLL = "scroll"
    TYPE_TEXT = "type_text"
    PRESS_KEY = "press_key"
    WAIT = "wait"
    FOCUS_WINDOW = "focus_window"
```

### 4.1 统一结构

```python
@dataclass(frozen=True)
class ActionTarget:
    """语义定位优先，坐标兜底。"""
    ref: str | None = None              # AX 元素引用（来自 computer_ui_tree）
    role: str | None = None
    title: str | None = None
    description: str | None = None
    occurrence: int | None = None
    pid: int | None = None
    window_index: int | None = None
    x: float | None = None
    y: float | None = None
    coordinate_space: str = "logical"   # physical | logical | screenshot


@dataclass(frozen=True)
class ComputerAction:
    action_type: ActionType
    target: ActionTarget
    arguments: dict                     # 已脱敏
    snapshot_id: str | None = None      # 观察快照；None 表示不校验
    expected_result: dict | None = None # 验证条件
    idempotency_key: str                # 由 (tenant, run, step, attempt) 派生
```

### 4.2 目标定位优先级（强制顺序）

1. **Accessibility 引用**（`ref`）— 最可靠
2. **应用结构化接口**
3. **OCR**（文本匹配）
4. **VLM**（视觉理解）
5. **坐标点击** — 最后兜底

**硬约束：** Workflow 步骤**不得**以原始绝对坐标作为唯一定位依据（见 [workflow-dsl.md](workflow-dsl.md)）。坐标兜底必须同时携带 `snapshot_id`。

### 4.3 定位歧义与失效（沿用现有语义）

| 情况 | 现有行为 | CC 保持 |
| --- | --- | --- |
| 快照失效（界面已变） | `ToolError::Computer("stale_target: ...")` | 动作状态 → `REJECTED`，要求重新观察 |
| 目标不唯一 | `ToolError::Computer("ambiguous_target: ...")` | 动作状态 → `REJECTED`，要求提供 `occurrence` 或用户选择 |
| 目标不存在 | 工具错误 | 动作状态 → `FAILED` |
| 快照超过 TTL | `stale_target`（现有 `SNAPSHOT_TTL = 120s`） | 同上 |

**硬约束：** `stale_target` / `ambiguous_target` 之后**禁止自动重放**，必须先重新观察。

## 5. 动作执行管线

```
Action Proposal
      │
      ▼
Schema Validation          tool_definitions.input_schema_json（现有）
      │
      ▼
Session Validation         computer_sessions.status 允许该动作？
      │
      ▼
Tenant / User Authorization  RLS + device_capabilities.granted（现有）
      │
      ▼
Risk Assessment            tool_policy.RISK_ORDER / SANDBOX_MAX_RISK（现有）
      │
      ▼
Approval Check             approval_gate.needs_approval → tool_approvals（现有）
      │
      ▼
Device Ownership Check     devices.status='active' + 定向 device_id（现有）
      │
      ▼
Execute                    device_tools.call_device_tool（现有）
      │
      ▼
Observe Again              computer_screenshot / computer_ui_tree（新增）
      │
      ▼
Verify Result              新增；设备回执只到 dispatched_unverified
      │
      ▼
Persist Trace              run_events + computer_actions + device_requests（现有+新增）
```

### 5.1 与现有实现的对应

| 步骤 | 现有实现 | CC 需补 |
| --- | --- | --- |
| Schema Validation | `tool_definitions.input_schema_json` | Action Schema 归一化层 |
| Session Validation | 无 | `computer_sessions` 状态检查 |
| Tenant Authorization | RLS + `device_capabilities` | 无 |
| Risk Assessment | `tool_policy.filter_tools` / `apply_sandbox` | 动作级风险分类 |
| Approval Check | `approval_gate.needs_approval` / `snapshot_digest` | `computer_action_approvals` 关联 |
| Device Ownership | `registry.invoke(session=...)` 能力校验 | 「单一输入控制者」服务端约束 |
| Execute | `computer_use::execute` + 单会话锁 | Move / Drag / Screenshot / Wait |
| **Observe Again** | 无（回执只到 `dispatched_unverified`） | **必须新增** |
| **Verify Result** | 无 | **必须新增** |
| Persist Trace | `append_run_event` + `device_requests` | `computer_actions` 落库 |

### 5.2 幂等与不确定状态（沿用现有账本）

现有 `services/agent_runtime/durable.py` 已实现：

- `idempotency_key(tenant_id, run_id, tool_call_id)`
- `agent_tool_executions.status ∈ {STARTED, SUCCEEDED, UNCERTAIN}`
- 中断的 `STARTED` 调用**故意**标记为 `UNCERTAIN`，平台不会自动重放

**CC 硬约束：**

| 情况 | 处理 |
| --- | --- |
| 动作明确未投递（`not_dispatched`） | 策略可决定是否重试 |
| 动作可能已投递（`dispatched_unverified` / `UNCERTAIN`） | **禁止自动重试**，先重新观察 |
| 已验证（`verified`） | 正常推进 |
| 目标失效 / 歧义 | 需要新快照或用户选择 |

设备侧 `receipt()` 已固定返回 `status: "dispatched_unverified"`，**不得**改为声称已验证。

## 6. 动作完成验证（CC-05 新增）

现有实现**没有**结果验证。这是 spec 明确的「不允许没有结果验证就认定任务成功」缺口。

### 6.1 验证方式

| 方式 | 实现 | 适用 |
| --- | --- | --- |
| 元素状态断言 | 重新 `computer_ui_tree`，检查目标元素 `value` / `enabled` / `focused` | 表单填写、按钮状态 |
| 窗口断言 | `computer_list_windows`，检查窗口标题/存在性 | 窗口切换、对话框弹出 |
| 文本断言 | OCR 或 AX `AXValue` | 文本出现 |
| 视觉断言 | VLM 判断截图 | 无法结构化断言时 |
| 无断言 | 显式标记 `verification: skipped` | 只在用户明确允许时 |

### 6.2 验证结果

```python
@dataclass(frozen=True)
class VerificationResult:
    status: str          # verified | failed | uncertain | skipped
    method: str          # element | window | text | visual | none
    observed: dict       # 实际观察到的状态
    expected: dict       # 期望状态
    detail: str
```

**硬约束：** `verification.status != "verified"` 时，动作**不得**进入 `VERIFIED` 状态；会话**不得**进入 `COMPLETED`。

## 7. 风险分类与策略

### 7.1 动作风险等级

| Action | risk_level | requires_approval | 理由 |
| --- | --- | --- | --- |
| `screenshot` | MEDIUM | false | 只读，但暴露屏幕内容 |
| `wait` | LOW | false | 无副作用 |
| `move` | MEDIUM | **true** | 改变用户可见指针位置 |
| `click` / `double_click` | HIGH | **true** | 可能触发任意应用动作 |
| `drag` | HIGH | **true** | 同上，且可能跨窗口 |
| `scroll` | HIGH | **true** | 现有决定 |
| `type_text` | HIGH | **true** | 可能写入任意内容 |
| `press_key` | HIGH | **true** | 快捷键可能触发删除等 |
| `focus_window` | HIGH | **true** | V067 强制 |

### 7.2 策略字段（`computer_sessions.policy_json`）

```json
{
  "allowed_actions": ["screenshot", "click", "type_text"],
  "max_risk_level": "HIGH",
  "application_allowlist": ["com.microsoft.VSCode"],
  "application_denylist": ["com.apple.keychainaccess"],
  "max_steps": 40,
  "max_duration_seconds": 600,
  "max_cost_usd": 2.0,
  "require_verification": true,
  "allow_coordinate_fallback": true
}
```

**硬约束：**
- `allowed_actions` 与 `max_risk_level` 必须由**可信工具注册表或服务端策略**决定，**不得**由模型计划参数自行声明。
- 沙箱模式沿用现有 `tool_policy.SANDBOX_MAX_RISK = "MEDIUM"`：受限子运行默认不可见高风险动作。
- `application_denylist` 必须包含密码管理器、钥匙串、系统设置等敏感应用。

### 7.3 密码与敏感输入防护

对应 spec 攻击场景 1「Agent 尝试点击密码输入框」：

| 防护 | 规则 |
| --- | --- |
| 元素角色识别 | AX `AXSecureTextField` / `AXSubrole` 含 secure 标记 → 动作拒绝 |
| 应用黑名单 | 密码管理器、钥匙串、浏览器密码管理器 → 拒绝 |
| 录制脱敏 | 密码输入只记录「发生了输入」，不记录内容 |
| 输入内容来源 | 沿用 `tool_selector.extract_text`：只取显式引号/反引号内容，**禁止从自然语言猜测** |

## 8. 紧急停止与输入释放

| 触发 | 处理 |
| --- | --- |
| 用户点击停止 | 服务端置 `computer_sessions.status='CANCELLED'`；停止派发新动作；调用设备侧 `cancel_pending()` |
| 用户接管 | `controller='user'`；Agent 停止自动输入；用户交还后 Agent **必须重新观察** |
| 设备断线 | `INTERRUPTED`；不进入终态；重连后重新观察 |
| 动作超时 | 标记 `UNCERTAIN`；**禁止自动重放**；先重新观察 |
| 权限被撤销 | 停止相关能力；拒绝后续同类动作 |

**硬约束（设备侧）：** `CANCELLED` 必须释放所有输入状态（鼠标按键、修饰键），不得在用户桌面留下粘住的按键。现有 `SessionSlot` 的 `Drop` 只释放会话锁，**不释放输入状态**——CC-02 必须补显式的输入释放路径。

## 9. 与现有工具的兼容策略

| 场景 | 处理 |
| --- | --- |
| 升级期间旧计划 | 保持 `snapshot_id` 可选（V085 语义）；不传时行为不变 |
| 已保存的审批参数 | 不改现有工具 schema；新参数只在新迁移中追加 |
| 旧 Agent 绑定 | `agent_tool_bindings` 用 `ON CONFLICT (agent_id, tool_id) DO UPDATE` 幂等更新 |
| 工具版本 | 现有 7 工具固定 `version='1.0.0'`；新增工具用 `1.0.0`，schema 变更走新迁移 UPDATE |
| 能力握手 | 新工具必须经 `device_capabilities.granted` 显式授权；迁移**不自动**给任何设备授权 |

**硬约束：** 迁移不得自动给任何设备授权新能力（沿用 V065 的做法：「迁移不会自动给任何设备授权这些能力，是否启用由管理员在设备页显式勾选」）。
