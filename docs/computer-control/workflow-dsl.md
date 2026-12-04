# IPX Computer Control · Workflow DSL（CC-00）

> 依赖 [architecture.md](architecture.md)、[domain-model.md](domain-model.md)、[action-schema.md](action-schema.md)。
> 本文定义 Computer Workflow DSL（CC-08 编译产物 / CC-10 重放输入）。
> **DSL 与现有 `workflow-ir.v1.json` 是两个不同契约**，不得混用（见 §7）。

## 1. 与现有工作流系统的关系

| 系统 | 位置 | 节点类型 | 用途 |
| --- | --- | --- | --- |
| 现有 DAG 引擎 | `services/workflow_engine/workflow_dag.py` | `SUPPORTED = {DATA_SET, DATA_COPY, DATA_MERGE, DATA_SUM, AGENT_QUERY}` | 数据编排 |
| Workflow IR 契约 | `contracts/json-schema/workflow-ir.v1.json` | `agent` `mcp_tool` `human_approval` `http` `query` `condition` `transform` `subworkflow` | Workflow Studio 编译产物 |
| 现有表 | V016 | `workflow_definitions` / `workflow_definition_versions` / `workflow_runs` / `workflow_node_runs` | 存储与执行 |
| **Computer Workflow DSL** | 本文 | 桌面动作步骤 | **CC 新增** |

**决策：Computer Workflow DSL 是独立契约，存 `computer_workflow_versions.dsl`（JSONB），不写入 `workflow_definition_versions.definition`。**

理由：
- 现有 DAG 引擎的 `SUPPORTED` 不含桌面动作，语义不匹配（桌面步骤是**串行、有状态、需重新观察**的，不是可并行的数据节点）。
- 现有 `compile_definition` 强制 `1..100` 节点、`depends_on` 无环、`condition.source` 必须是显式依赖——这些约束对桌面流程过于严格（桌面流程需要顺序语义与失败恢复路径）。
- 现有 `workflow_runs.temporal_workflow_id UNIQUE` 与 `computer_workflow_runs` 语义不同。

**但 CC 复用：** Temporal（`services/workflow_engine/worker.py` 已集成）、`execution_runs`、`run_events`、Skill Registry。

## 2. DSL 结构

```yaml
workflow:
  id: export-report
  version: 1

  inputs:
    start_date:
      type: date
      required: true
    end_date:
      type: date
      required: true

  preconditions:
    - app_available: report-app
    - window_focused: { role: window, name: "Report App" }

  steps:
    - id: open_report
      action: click
      target:
        role: button
        name: Reports

    - id: set_start_date
      action: fill
      target:
        role: textbox
        name: Start Date
      value: "{{inputs.start_date}}"

    - id: set_end_date
      action: fill
      target:
        role: textbox
        name: End Date
      value: "{{inputs.end_date}}"

    - id: export
      action: click
      target:
        role: button
        name: Export
      expect:
        element: { role: button, name: Export, enabled: false }

    - id: verify
      action: verify
      expected: download_completed

  recovery:
    on_timeout: pause_for_review
    on_target_not_found: pause_for_review
    on_ambiguous_target: pause_for_review
```

## 3. 字段定义

### 3.1 顶层

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `workflow.id` | 是 | 工作流标识；与 `computer_workflows.name` 对应 |
| `workflow.version` | 是 | 版本号；与 `computer_workflow_versions.version` 一致 |
| `inputs` | 否 | 输入参数声明 |
| `preconditions` | 否 | 前置条件；不满足则**安全暂停**，不执行 |
| `steps` | 是 | 步骤列表；**顺序执行** |
| `recovery` | 否 | 失败恢复策略 |

### 3.2 `inputs`

```yaml
inputs:
  <name>:
    type: string | integer | number | boolean | date | datetime
    required: true | false
    default: <value>
    pattern: <regex>          # 可选
    enum: [...]               # 可选
```

**硬约束：** 输入参数必须显式声明类型与必填性。运行时从 Agent 或用户获取值，**不得**由模型猜测填充（沿用 `tool_selector.extract_text` 的既有原则）。

### 3.3 `preconditions`

| 类型 | 语义 | 不满足时 |
| --- | --- | --- |
| `app_available` | 指定应用已安装并可启动 | 暂停 |
| `window_focused` | 指定窗口处于前台 | 暂停或尝试 `focus_window`（由策略决定） |
| `element_present` | 指定元素存在 | 暂停 |
| `permission_granted` | 指定 OS 权限已授予 | 暂停并引导授权 |
| `device_capable` | 设备具备所需能力 | 暂停 |

**硬约束：** 前置条件不满足时**必须安全暂停**，不得盲目继续。

### 3.4 `steps[].action`

| action | 对应 Action Schema | 说明 |
| --- | --- | --- |
| `click` | `Click` | — |
| `double_click` | `DoubleClick` | 归一化为 `click` + `click_count=2` |
| `fill` | `TypeText`（`replace=true`） | 填入表单字段 |
| `type` | `TypeText` | 追加输入 |
| `press` | `PressKey` | 快捷键 |
| `scroll` | `Scroll` | — |
| `move` | `Move` | — |
| `drag` | `Drag` | — |
| `focus` | `FocusWindow` | — |
| `wait` | `Wait` | — |
| `screenshot` | `Screenshot` | — |
| `verify` | — | 纯验证步骤，不产生输入 |

### 3.5 `steps[].target`（**语义定位强制**）

```yaml
target:
  ref: "<ax-ref>"              # 最可靠：来自观察的元素引用
  role: button                 # 语义角色
  name: Reports                # 控件名称
  description: <text>
  occurrence: 0                # 同名元素消歧
  pid: 12345                   # 进程限定
  window_index: 0
  app: com.example.app         # 应用限定
  x: 100                       # 坐标兜底（仅在 allow_coordinate_fallback 时）
  y: 200
  coordinate_space: logical
```

**硬约束（spec 验收要求）：编译出来的工作流不得依赖原始绝对坐标作为唯一定位依据。**

| 规则 | 说明 |
| --- | --- |
| 坐标不得唯一 | `target` 只有 `x`/`y` 而无任何语义字段 → **静态校验失败** |
| 坐标必须配语义 | 有 `x`/`y` 时必须同时有 `role`/`name`/`ref`/`app` 之一 |
| 坐标必须配快照 | 使用坐标兜底时，执行时必须携带当前 `snapshot_id` |
| 优先 `ref` | 编译器应优先从录制中提取 AX 引用而非坐标 |

### 3.6 `steps[].expect`（步骤级验证）

```yaml
expect:
  element: { role: button, name: Export, enabled: false }
  window: { title: "Export complete" }
  text: "Download finished"
  value: { role: textbox, name: Start Date, equals: "{{inputs.start_date}}" }
```

**硬约束：** 每个产生输入的步骤**必须**有 `expect` 或后续 `verify` 步骤。无验证的动作序列不得进入 `COMPLETED`。

### 3.7 `steps[].on_error`（步骤级恢复）

```yaml
on_error:
  retry: { max_attempts: 2, delay_ms: 1000, requires_observation: true }
  pause_for_review: true
  abort: true
  skip: true
```

**硬约束：**

| 失败类型 | 允许的处理 |
| --- | --- |
| 参数错误 / 策略拒绝 | **不重试** |
| 目标未找到 | 重新观察后有限重试，或 `pause_for_review` |
| 目标歧义 | `pause_for_review`（需用户选择） |
| 动作超时 / 结果未知 | **禁止自动重试**；必须 `requires_observation: true` 先重新观察 |
| 权限被撤销 | `abort` |
| 用户取消 | `abort` |

### 3.8 `recovery`（全局恢复）

```yaml
recovery:
  on_timeout: pause_for_review
  on_target_not_found: pause_for_review
  on_ambiguous_target: pause_for_review
  on_permission_lost: abort
  on_device_disconnected: pause_for_review
  max_total_attempts: 5
  max_duration_seconds: 600
```

取值：`pause_for_review` | `abort` | `retry_with_observation`。

**硬约束：** `on_device_disconnected` 不得为 `abort` 之外的「成功」路径——断线必须进入 `INTERRUPTED`，不得视为完成。

## 4. 静态校验规则（CC-08）

编译器必须执行以下校验，任一失败则拒绝发布。

| # | 规则 |
| --- | --- |
| 1 | `workflow.id` 非空且符合 `^[a-z][a-z0-9-]{1,63}$` |
| 2 | `workflow.version` ≥ 1 |
| 3 | `steps` 非空且 ≤ 200（与 `workflow-ir.v1.json` 的 `maxItems: 200` 一致） |
| 4 | 步骤 `id` 非空、唯一、长度 ≤ 128 |
| 5 | `action` 在允许集合内 |
| 6 | **`target` 不得仅含坐标**（必须至少有一个语义字段） |
| 7 | `{{...}}` 引用只能指向已声明的 `inputs` 或前序步骤的输出 |
| 8 | 引用前序步骤输出时，步骤顺序必须在前（**顺序执行，无环**） |
| 9 | 每个产生输入的步骤有 `expect`，或存在后续 `verify` 步骤 |
| 10 | `on_error.retry.max_attempts` ∈ 1..8（与现有 DAG 引擎一致） |
| 11 | `timeout_seconds` ∈ (0, 3600]（与现有 DAG 引擎一致） |
| 12 | 产生输入的步骤不得缺少 `on_error` 或全局 `recovery` |
| 13 | `preconditions` 引用的应用/权限必须在 Skill Manifest 的 `requirements` 中声明 |
| 14 | 动作集合不得超出 Skill Manifest 的 `permissions` |
| 15 | 不得包含未脱敏的敏感字段（密码、令牌、密钥、剪贴板） |

**硬约束：** 静态校验失败的 DSL 不得写入 `computer_workflow_versions`，不得发布为 Skill。

## 5. 编译（CC-08：Recording → DSL）

### 5.1 输入

`computer_recordings` + `computer_recording_steps`（含 `sanitized_payload`、`target_element_json`、`screenshot_artifact_id`、`redaction_flags`）。

### 5.2 编译步骤

| # | 步骤 | 产物 |
| --- | --- | --- |
| 1 | 读取 Recording Artifact | 原始事件序列 |
| 2 | 按 `sequence` 重建动作顺序 | 有序事件 |
| 3 | 识别重复动作（连续相同目标） | 去重/合并 |
| 4 | 识别目标控件 | `target`（优先 AX `ref` / `role` / `name`） |
| 5 | 识别输入参数 | `inputs`（把字面量提升为参数） |
| 6 | 识别页面状态变化 | `expect` / `verify` |
| 7 | 生成语义操作 | `action` + `target` |
| 8 | 生成步骤依赖 | 顺序语义（无 `depends_on`） |
| 9 | 生成条件判断 | `preconditions` |
| 10 | 生成验证条件 | `expect` |
| 11 | 生成失败恢复路径 | `on_error` / `recovery` |
| 12 | 输出 Workflow DSL | `dsl` JSONB |
| 13 | 执行静态校验 | §4 |
| 14 | 生成可视化流程 | 前端流程图数据 |

### 5.3 硬约束

| 约束 | 说明 |
| --- | --- |
| **不得只记录坐标** | 录制时必须同时捕获 AX 状态变化（现有 `computer_ui_tree` 已提供），否则编译产物无法语义定位 |
| 敏感字段不得成为参数 | 密码、令牌、密钥不得作为 `inputs` 或 `value` 永久保存 |
| 不得自动发布 | 编译产物为 `DRAFT`；发布需人工确认与审批 |
| 参数提升需人工确认 | 字面量提升为 `inputs` 的决定必须可审阅 |

## 6. 重放（CC-10：DSL → 执行）

### 6.1 执行流程

```
加载 Workflow Version
      │
      ▼
验证设备能力（device_capabilities + 设备侧 capabilities()）
      │
      ▼
验证应用环境（preconditions）
      │
      ▼
验证前置条件（不满足 → 安全暂停）
      │
      ▼
创建 Workflow Run（computer_workflow_runs + execution_runs）
      │
      ▼
┌───▶ 逐步解析 DSL
│      │
│      ▼
│   获取最新 Observation（computer_ui_tree / computer_screenshot）
│      │
│      ▼
│   重新定位目标控件（语义优先；歧义 → 暂停）
│      │
│      ▼
│   执行动作（经 Action Executor + 审批）
│      │
│      ▼
│   检查执行结果（expect / verify）
│      │
│      ├── 失败 → on_error / recovery
│      ├── 需要审批 → 暂停等待
│      └── 成功 → 下一步
│      │
└──────┘
      │
      ▼
保存执行结果 + 更新 Skill 执行统计
```

### 6.2 硬约束（spec 明确要求）

| 约束 | 说明 |
| --- | --- |
| **不得从头播放旧坐标** | 每一步必须根据**当前界面**重新定位，并验证前置状态 |
| **无法可靠定位时安全暂停** | 不得盲目点击 |
| 界面变化后必须重新观察 | 依赖 `snapshot_id` 失效机制（现有 `stale_target`） |
| 断点恢复 | `computer_workflow_runs.current_step_id` 记录进度；恢复时从该步骤重新观察开始 |
| 顺序执行 | 桌面步骤不得并行（设备侧单会话互斥锁已强制串行） |

### 6.3 验收（spec 原文）

> 在窗口大小、界面布局发生合理变化时，工作流仍能通过语义定位正确执行；无法可靠定位时安全暂停，而不是盲目点击。

## 7. 与 `workflow-ir.v1.json` 的边界

| 项 | `workflow-ir.v1.json` | Computer Workflow DSL |
| --- | --- | --- |
| 用途 | Workflow Studio 通用编排 | 桌面动作序列 |
| 节点类型 | 8 种（`agent` `mcp_tool` `human_approval` `http` `query` `condition` `transform` `subworkflow`） | 12 种桌面动作 + `verify` |
| 并发 | `depends_on` + `edges`（DAG） | **严格顺序** |
| 审批节点 | `human_approval` 需 `operation` `approvers` `ttl_seconds` `params` | 复用 `tool_approvals`（不新增审批节点类型） |
| 存储 | `workflow_definition_versions.definition` | `computer_workflow_versions.dsl` |
| 校验 | `compile_definition`（1..100 节点、无环、条件源必须是依赖） | 本文 §4（15 条） |

**硬约束：** 不得把桌面步骤塞进 `workflow_definition_versions.definition`；不得给现有 DAG 引擎的 `SUPPORTED` 添加桌面节点类型。

## 8. Skill Manifest（CC-09）

发布为 Skill 时写入 `skill_definitions` + `skill_versions`，复用现有契约 `contracts/json-schema/skill-manifest.v1.json`。

现有契约字段：`name` `version` `description` `entrypoint` `scope ∈ {personal, department, enterprise}` `owner` `tools` `permissions`（模式 `^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$`）`inputs` `outputs` `risk_level ∈ 0..3`。

### 8.1 CC 扩展（写入 `skill_definitions.manifest_json`，V102 已提供该列）

```yaml
skill:
  name: export-report
  type: computer_workflow
  version: 1.0.0
  scope: enterprise

  inputs:
    start_date: date
    end_date: date

  requirements:
    applications:
      - report-app
    permissions:
      - screen_recording
      - accessibility
    device_capabilities:
      - computer_click
      - computer_type
      - computer_ui_tree

  permissions:
    - screenshot
    - accessibility_read
    - click
    - type_text

  workflow:
    workflow_id: export-report
    version: 1

  risk_level: 2
```

### 8.2 硬约束

| 约束 | 说明 |
| --- | --- |
| 复用现有 Skill Registry | 不得创建 Agent 可见的独立技能数据源 |
| `type: computer_workflow` 需在现有契约中登记 | 若 `skill-manifest.v1.json` 需扩展 `type` 字段，必须同步更新契约文件 |
| `permissions` 必须符合现有模式 | `^[a-z][a-z0-9_]*:[a-z][a-z0-9_*]*$` 或按现有约定 |
| `device_capabilities` 必须与 `tool_definitions` 一致 | 不得声明设备不具备的能力 |
| 发布审批 | 发布为 Skill 需人工审批 |
| 版本回滚 | 复用 `POST /api/skills/{id}/rollback` |
| 技能撤销 | 复用 `DELETE /api/skills/{id}` |
| 运行权限校验 | 每次执行前校验 `agent_skill_bindings` + `device_capabilities` + Skill `permissions` |
| 一次成功点击不得晋升为技能 | 必须经过验证、版本化、授权 |

## 9. 示例：完整 DSL

```yaml
workflow:
  id: open-project-and-run-tests
  version: 1

  inputs:
    project_path:
      type: string
      required: true
      pattern: "^(?!/).*$"

  preconditions:
    - app_available: com.microsoft.VSCode
    - permission_granted: accessibility
    - device_capable: computer_click

  steps:
    - id: focus_editor
      action: focus
      target:
        app: com.microsoft.VSCode
      expect:
        window: { app: com.microsoft.VSCode }
      on_error:
        abort: true

    - id: open_file
      action: click
      target:
        role: treeitem
        name: "config.yaml"
      expect:
        element: { role: textbox, name: "config.yaml", focused: true }
      on_error:
        retry: { max_attempts: 1, requires_observation: true }
        pause_for_review: true

    - id: edit_value
      action: fill
      target:
        role: textbox
        name: "timeout"
      value: "30"
      expect:
        value: { role: textbox, name: "timeout", equals: "30" }
      on_error:
        pause_for_review: true

    - id: save
      action: press
      target:
        keys: ["cmd", "s"]
      expect:
        element: { role: textbox, name: "config.yaml", dirty: false }
      on_error:
        pause_for_review: true

    - id: verify_saved
      action: verify
      expected:
        element: { role: textbox, name: "config.yaml", dirty: false }

  recovery:
    on_timeout: pause_for_review
    on_target_not_found: pause_for_review
    on_ambiguous_target: pause_for_review
    on_permission_lost: abort
    on_device_disconnected: pause_for_review
    max_total_attempts: 5
    max_duration_seconds: 300
```

## 10. 版本与不可变性

| 项 | 规则 |
| --- | --- |
| `computer_workflow_versions.dsl` | 已发布版本**不可修改**；`dsl_sha256` 校验 |
| 编辑后生成新版本 | 工作流编辑后必须创建新 `version`，不得原地修改 |
| 回滚 | 复用 `POST /api/skills/{id}/rollback`（现有接口） |
| 编译来源 | `source_recording_id` 记录来源录制，可追溯 |
