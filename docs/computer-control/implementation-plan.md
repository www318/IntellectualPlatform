# IPX Computer Control · 实施计划（CC-00）

> 依赖本文档目录全部文件。本文定义 CC-01～CC-14 的依赖顺序、文件级任务、验收门禁与提交分组。
> **CC-00 已完成**（本文档目录即 CC-00 交付物）。

## 1. 依赖顺序（严格串行，不可跳阶段）

```
CC-00 架构基线 ✅
   │
   ▼
CC-01 权限管理 ──▶ CC-02 原生后端（含截图） ──▶ CC-03 观察引擎
                                                      │
                                                      ▼
                                              CC-04 会话管理
                                                      │
                                                      ▼
                                              CC-05 动作执行与安全
                                                      │
                                                      ▼
                                              CC-06 Agent 闭环
                                                      │
                          ┌───────────────────────────┤
                          ▼                           ▼
                  CC-07 录制引擎              （CC-06 之后可并行准备）
                          │
                          ▼
                  CC-08 工作流编译
                          │
                          ▼
                  CC-09 技能集成
                          │
                          ▼
                  CC-10 重放引擎
                          │
                          ▼
                  CC-11 画中画
                          │
                          ▼
                  CC-12 工作台
                          │
                          ▼
                  CC-13 安全与可靠性验收
                          │
                          ▼
                  CC-14 生产发布
```

**为什么不能并行：** 每个阶段都依赖前一阶段的**接口契约**。可并行的只有「已冻结契约两侧的工作」，例如 CC-07 的前端录制时间线与 Rust 录制事件实现——但必须先冻结事件契约。

## 2. 里程碑

| 里程碑 | 阶段 | 交付能力 |
| --- | --- | --- |
| **M1：Computer Runtime** | CC-01～CC-06 | 真正能够控制电脑 |
| **M2：Workflow Intelligence** | CC-07～CC-10 | 录制、编译、技能化、自动重放 |
| **M3：Desktop Product** | CC-11～CC-14 | 画中画、完整工作台、跨平台和生产发布 |

## 3. 提交分组

| 提交组 | 内容 | 阶段 |
| --- | --- | --- |
| CC-00 | 设计基线、架构文档 | ✅ 已完成 |
| CC-01～02 | Rust Native Backend | M1 |
| CC-03～04 | Observation / Session | M1 |
| CC-05～06 | Action / Agent Integration | M1 |
| CC-07～08 | Recorder / Workflow Compiler | M2 |
| CC-09～10 | Skill / Replay | M2 |
| CC-11～12 | PiP / Workbench | M3 |
| CC-13 | 安全与可靠性 | M3 |
| CC-14 | 发布与验收 | M3 |

**硬约束：**
- 每组独立测试、独立提交。**不得**把所有代码堆在一个 800 文件的大提交中。
- **不得**把未推送的 Workspace Shell（B3-07）改动混入 CC 提交。
- 提交时按路径精确暂存，**不得**使用 `git add -A`，避免把并行工作流的改动混入 CC 提交。

## 4. 每阶段统一开发流程（15 步）

每个 CC 阶段严格执行：

1. 读取当前仓库实现，确认已有能力
2. 检查依赖和开源许可证
3. 输出本阶段文件级任务清单
4. 编写接口和数据契约
5. 编写测试
6. 实现 Rust / Python / TypeScript 代码
7. 接入现有系统
8. 运行单元测试
9. 运行集成测试
10. 运行相关回归
11. 检查权限、租户和资源安全
12. 更新文档
13. 检查 Git 变更范围
14. 独立提交
15. 进入下一阶段

**门禁规则：** 阶段门禁失败**不得**把该阶段标记为完成。

**基线规则：** 已有仓库若存在历史测试失败，需记录原有失败基线；不得把历史失败混进新增功能的通过率，也不得因为新增测试通过就宣布整个工程全绿。

## 5. CC-01：System Permission Manager

### 5.1 现状

**PARTIAL。** `computer_use.rs` 只有内联 `require_accessibility()` → `AXIsProcessTrusted()`。

### 5.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `desktop/runtime/src/computer/permission.rs` | 新建：`PermissionType` `PermissionStatus`、三类权限检测、撤销检测、状态缓存 |
| `desktop/runtime/src/computer/mod.rs` | 新建：模块声明 |
| `desktop/runtime/src/lib.rs` | 修改：导出 `computer` 模块 |
| `desktop/runtime/src/computer_use.rs` | 修改：`require_accessibility()` 委托给 `permission` 模块；**保持现有行为不变** |
| `desktop/src-tauri/src/lib.rs` | 修改：新增 `computer_permissions` `computer_request_permission` `computer_open_settings` 命令 |
| `desktop/src/app/pages/computer-control/PermissionCenterPage.tsx` | 新建：权限展示与引导 |
| `desktop/src/app/api/computer-control.ts` | 新建：API 客户端 |
| `deployments/postgres/migrations/V135__*.sql` | 新建：`devices` 字段扩展（`computer_capable` `os_version` `permission_snapshot_json` `permission_reported_at`） |
| `services/api/routers/devices.py` | 修改：新增 `GET /{id}/permissions`、`POST /{id}/permissions/refresh` |

### 5.3 验收门禁

- 没有权限时，系统**不允许**调用对应的原生能力
- 权限状态缓存**不得**作为最终授权依据
- 权限丢失时停止相关能力，会话进入 `INTERRUPTED`（非成功）
- 测试覆盖：已授权 / 未授权 / 用户拒绝 / 用户撤销 / 应用重启 / 运行期间权限变化
- 迁移通过 `scripts/check_migration_integrity.py` 与 `tests/test_contracts.py`

## 6. CC-02：Native Computer Backend

### 6.1 现状

**PARTIAL。** AX / CGEvent / 窗口枚举已实现；**截图采集、多显示器、DPI、坐标空间抽象、Move / Drag / Wait 全部缺失**。

### 6.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `desktop/runtime/src/computer/backend.rs` | 新建：`ComputerBackend` trait、`DisplayInfo`、`Point`、`CoordinateSpace` |
| `desktop/runtime/src/computer/capture.rs` | 新建：截图采集（macOS / Windows / Linux） |
| `desktop/runtime/src/computer/accessibility.rs` | 新建：从 `computer_use.rs` 迁移 AX 实现 |
| `desktop/runtime/src/computer/input.rs` | 新建：从 `computer_use.rs` 迁移输入注入；**新增输入状态释放** |
| `desktop/runtime/src/computer/coordinates.rs` | 新建：坐标变换（物理 / 逻辑 / 截图像素） |
| `desktop/runtime/src/computer_use.rs` | 修改：渐进迁移，**期间保持可用** |
| `desktop/runtime/Cargo.toml` | 修改：新增截图/图像依赖（需先做可行性验证） |
| `deployments/postgres/migrations/V136__*.sql` | 新建：4 个新工具定义（`computer_screenshot` `computer_move` `computer_drag` `computer_wait`） |
| `tests/computer_control/unit/` | 新建：坐标、动作、状态机测试 |

### 6.3 实施顺序（spec 规定）

1. 定义 `ComputerBackend` Trait
2. 定义 Display / Window / App 数据结构
3. 实现 macOS 采集（**依赖可行性验证结果**）
4. 实现 Accessibility API（迁移）
5. 实现鼠标移动和点击（迁移 + Move）
6. 实现键盘输入和按键（迁移）
7. 实现滚动和拖拽（迁移 + Drag）
8. 实现多显示器支持
9. 实现 DPI、坐标转换和屏幕缩放
10. 实现资源释放
11. 实现设备能力检测
12. 定义 Windows / Linux Backend 适配接口

### 6.4 验收门禁

- **不依赖 AI**，即可通过 Rust 单元测试和本机测试完成截图、点击、键盘、滚动
- 测试覆盖：不同分辨率 / Retina 缩放 / 多显示器 / 鼠标边界 / **输入释放** / 截图生命周期 / 后端异常恢复
- 新增工具**不得**自动授权给任何设备（沿用 V065 做法）
- 迁移同步 identity-java 镜像；`REQUIRED_SCHEMA_VERSION` 更新

## 7. CC-03：Observation Engine

### 7.1 现状

**PARTIAL。** AX 树与窗口枚举已实现；截图、OCR、元素索引、坐标统一映射、Observation Bundle、脱敏、缓存过期**缺失**。

### 7.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/observation/observation_service.py` | 新建 |
| `services/computer_control/observation/screenshot.py` | 新建：截图引用管理（对象存储） |
| `services/computer_control/observation/accessibility.py` | 新建 |
| `services/computer_control/observation/ocr.py` | 新建：屏幕 OCR |
| `services/computer_control/observation/element_resolver.py` | 新建：元素索引与定位 |
| `deployments/postgres/migrations/V137__*.sql` | 新建：`computer_observations` 表 |
| `desktop/runtime/src/computer/ocr.rs` | 新建：屏幕 OCR（复用 `objc2-vision` 模式） |

### 7.3 验收门禁

- 准确识别常见桌面应用的窗口、菜单、按钮、文本框和控件状态
- **对不可访问的控件明确标记，而不是伪造信息**
- 截图**不入库**（走对象存储 + `artifacts.object_key`）；**不得** base64 进帧
- 观察结果做权限检查与脱敏
- 缓存有上限与过期策略

## 8. CC-04：Computer Session Manager

### 8.1 现状

**PARTIAL。** 设备注册/认证/撤销/能力清单/连接状态已实现；**Computer Session、Session Policy、Lease、超时回收、多设备隔离缺失**。

### 8.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/domain/state_machine.py` | 新建：Session 状态机 |
| `services/computer_control/device/device_session.py` | 新建：会话与租约 |
| `deployments/postgres/migrations/V138__*.sql` | 新建：`computer_sessions` 表 + `execution_runs.kind` CHECK 放宽 |
| `services/api/execution_events.py` | 修改：`RUN_KINDS` 加入 `computer` |
| `contracts/json-schema/execution-run-event.v1.schema.json` | 修改：`payload.run_kind` enum 加入 `computer` |
| `services/api/routers/computer_control.py` | 新建：会话 API |

### 8.3 验收门禁

- 能创建会话、断线、恢复、取消
- **不同租户不能访问彼此设备**
- **同一设备默认只能有一个主动输入控制者**（数据库唯一部分索引 + 设备侧互斥锁）
- `INTERRUPTED` **不得**映射为任何终态

## 9. CC-05：Action Executor & Safety Engine

### 9.1 现状

**PARTIAL。** 工具策略、审批、幂等账本、动作执行已实现；**Action Schema 归一化、Action Validator、应用白名单、动作完成验证、撤销与紧急停止、输入状态释放缺失**。

### 9.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/domain/enums.py` | 新建：`ActionType` 等 |
| `services/computer_control/domain/models.py` | 新建：`ComputerAction` `ActionTarget` |
| `services/computer_control/executor/executor.py` | 新建 |
| `services/computer_control/executor/action_policy.py` | 新建：复用 `tool_policy` |
| `services/computer_control/executor/action_validator.py` | 新建 |
| `services/computer_control/executor/recovery.py` | 新建 |
| `deployments/postgres/migrations/V139__*.sql` | 新建：`computer_actions` + `computer_action_approvals` 表 |
| `desktop/runtime/src/computer/input.rs` | 修改：**输入状态释放** |

### 9.3 验收门禁

- **未授权动作不能到达原生输入层**
- **用户停止后不再产生新动作**
- 审批拒绝不能执行动作
- 审批通过后参数变化必须被拒绝
- 无验证的动作不得进入 `VERIFIED`；会话不得进入 `COMPLETED`

## 10. CC-06：Agent Computer Use Integration

### 10.1 现状

**PARTIAL。** Agent Runtime、Tool Registry、多模态 Provider、Temporal、Run/Trace、Cost Ledger 已存在；**Observe → Plan → Act → Verify 循环、Prompt Builder、Action Parser、预算控制缺失**。

### 10.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/planner/planner.py` | 新建 |
| `services/computer_control/planner/prompt_builder.py` | 新建 |
| `services/computer_control/planner/action_parser.py` | 新建：模型输出 JSON Schema 验证 |
| `services/computer_control/planner/verifier.py` | 新建 |
| `services/computer_control/integrations/tool_registry.py` | 新建：复用 `tool_definitions` |
| `services/computer_control/integrations/run_trace.py` | 新建：复用 `execution_events` |
| `services/computer_control/integrations/approval.py` | 新建：复用 `approval_gate` |
| `services/computer_control/service.py` | 新建 |
| `services/computer_control/api.py` | 新建 |

### 10.3 验收门禁

- Agent 可通过**真实模型 Provider** 完成一个简单的本地桌面任务
- **每一步都可以追溯**（Run / Trace 完整）
- 最大步骤数、最大执行时间、Token 与成本预算全部生效
- 模型调用失败与任务中断可恢复
- 取消必须传播到并发任务与子进程

## 11. CC-07：Recorder Engine

### 11.1 现状

**MISSING。** 无任何录制实现。

### 11.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `desktop/runtime/src/computer/recorder.rs` | 新建：鼠标/键盘/窗口/AX 事件捕获 |
| `services/computer_control/recorder/recorder.py` | 新建 |
| `services/computer_control/recorder/event_capture.py` | 新建 |
| `services/computer_control/recorder/sanitizer.py` | 新建：脱敏 |
| `services/computer_control/recorder/recording_repository.py` | 新建 |
| `deployments/postgres/migrations/V140__*.sql` | 新建：`computer_recordings` + `computer_recording_steps` 表 |
| `desktop/src/app/pages/computer-control/RecorderPage.tsx` | 新建 |

### 11.3 验收门禁

- 能录制用户完成一次完整桌面操作，并**完整还原事件时间线**
- 密码、令牌、剪贴板内容**不落库**
- **不得**记录未授权的后台窗口内容
- 支持暂停/继续录制、用户删除录制内容
- 统一时间戳与序列号

## 12. CC-08：Workflow Compiler

### 12.1 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/workflow/dsl.py` | 新建：DSL 模型 |
| `services/computer_control/workflow/compiler.py` | 新建 |
| `services/computer_control/workflow/verification.py` | 新建：静态校验（15 条） |
| `deployments/postgres/migrations/V141__*.sql` | 新建：`computer_workflows` + `computer_workflow_versions` 表 |
| `desktop/src/app/pages/computer-control/WorkflowEditorPage.tsx` | 新建 |

### 12.2 验收门禁

- 编译产物**不依赖原始绝对坐标作为唯一定位依据**
- 通过静态校验（[workflow-dsl.md](workflow-dsl.md) §4 的 15 条）
- 编译产物为 `DRAFT`，**不得**自动发布

## 13. CC-09：Skill Integration

### 13.1 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/integrations/skill_registry.py` | 新建：复用 `skill_definitions` / `skill_versions` |
| `contracts/json-schema/skill-manifest.v1.json` | 修改：登记 `type: computer_workflow`（如需扩展） |
| `services/api/routers/skills.py` | 修改：支持 computer_workflow 类型 |

### 13.2 验收门禁

- Agent 能发现技能、读取参数、检查权限、调用技能并获得执行结果
- **不得**独立创建 Agent 可见的技能数据源
- 一次成功点击**不得**直接晋升为永久可信技能

## 14. CC-10：Workflow Replay Engine

### 14.1 文件级任务

| 文件 | 动作 |
| --- | --- |
| `services/computer_control/workflow/interpreter.py` | 新建 |
| `services/computer_control/workflow/replay.py` | 新建 |
| `deployments/postgres/migrations/V142__*.sql` | 新建：`computer_workflow_runs` 表 |

### 14.2 验收门禁（spec 原文）

> 在窗口大小、界面布局发生合理变化时，工作流仍能通过语义定位正确执行；无法可靠定位时安全暂停，而不是盲目点击。

- **不得**简单地从头播放旧坐标
- 每一步必须根据当前界面重新定位，并验证前置状态
- 支持断点恢复

## 15. CC-11：Picture-in-Picture

### 15.1 现状

**MISSING。** `tauri.conf.json` 仅一个 `main` 窗口；无 always-on-top。

### 15.2 文件级任务

| 文件 | 动作 |
| --- | --- |
| `desktop/src-tauri/src/computer/pip.rs` | 新建：PiP 窗口管理 |
| `desktop/src-tauri/tauri.conf.json` | 修改：新增 PiP 窗口配置（或运行时创建） |
| `desktop/src-tauri/capabilities/default.json` | 修改：PiP 窗口权限 |
| `desktop/src/app/pages/computer-control/PipWindow.tsx` | 新建 |

### 15.3 验收门禁

- Agent 执行期间用户可看到实时画面，并**随时停止或接管**
- 窗口关闭时的安全处理（不得留下粘住的输入状态）
- 接管后 Agent 停止自动输入；交还后 Agent **必须重新观察**

## 16. CC-12：Computer Control Workbench

### 16.1 硬约束

- **不得新建导航系统。** 沿用 B3-07 已建立的五大工作区、路由、标签、Inspector 与 Design System。
- Computer Control 放到现有 **Agent 工作区**的专业页面中。
- **所有页面接真实 API、SSE 和状态管理，不允许用静态假数据冒充已实现功能。**

### 16.2 页面清单

| 页面 | 功能 |
| --- | --- |
| Computer Dashboard | 设备状态、运行状态、权限 |
| Device Management | 复用现有 `DevicesPage.tsx` |
| Permission Center | 系统权限配置 |
| Computer Sessions | 会话列表 |
| Computer Session Detail | 实时截图和动作时间线 |
| Recorder Workbench | 操作录制 |
| Recording Timeline | 操作记录编辑 |
| Workflow Editor | 流程编辑 |
| Skill Management | 复用现有 `SkillsPage.tsx` |
| Execution History | 执行历史 |
| Computer Settings | 系统配置 |
| Picture-in-Picture | 悬浮控制 |

### 16.3 交互要求

- 设备离线时禁用启动
- 权限不足时跳转权限引导
- 录制过程中实时展示操作
- 工作流编辑后生成新版本
- 执行失败时展示具体步骤和错误
- 高风险操作弹出统一审批
- 点击某个动作可查看截图、参数、结果和 Run Trace

### 16.4 设计约束

- 遵循「Professional. Quiet. Precise.」设计哲学
- 遵循 `DESIGN_PHILOSOPHY.md` / `DESIGN_SYSTEM.md` 与统一设计令牌
- 禁止无意义渐变、过度圆角、嵌套卡片、装饰性图标、紫蓝色渐变与 Glow、大面积阴影、统一 Dashboard 模板
- 全零统计数字的统计条必须隐藏
- 严格匹配真实功能状态，标注 Implemented / Partial / Planned

## 17. CC-13：Security / Reliability / Cross-platform Acceptance

### 17.1 测试套件

```
tests/computer_control/
├── unit/
│   ├── test_action_schema.py
│   ├── test_action_policy.py
│   ├── test_session_state.py
│   ├── test_observation.py
│   ├── test_workflow_compiler.py
│   └── test_workflow_replay.py
├── integration/
│   ├── test_device_gateway.py
│   ├── test_computer_session.py
│   ├── test_tool_registry.py
│   ├── test_approval.py
│   ├── test_temporal_resume.py
│   └── test_skill_integration.py
├── security/
│   ├── test_tenant_isolation.py
│   ├── test_device_authorization.py
│   ├── test_action_replay.py
│   ├── test_sensitive_capture.py
│   └── test_emergency_stop.py
└── e2e/
    ├── device-registration.spec.ts
    ├── computer-control.spec.ts
    ├── recording.spec.ts
    ├── workflow-replay.spec.ts
    ├── approval.spec.ts
    └── picture-in-picture.spec.ts
```

### 17.2 测试层要求

| 测试层 | 测试对象 | 需要真实设备 |
| --- | --- | --- |
| Rust Unit | 坐标、动作、状态机 | 否 |
| Python Unit | Planner、Policy、Compiler | 否 |
| API Integration | 会话、审批、租户隔离 | 否 |
| Gateway Integration | WebSocket、设备身份 | 模拟设备即可 |
| Native Integration | 截图、键盘、鼠标 | **是** |
| Desktop E2E | Tauri 窗口、录制、PiP | **是** |
| Model E2E | 真实模型完成任务 | **是** |
| Production Acceptance | 长时间运行、安装、权限 | **是** |

**硬约束：** Model E2E **不能全部用确定性替身**。确定性替身适合验证执行器；真实模型测试才能验证视觉理解、操作规划和上下文管理。

### 17.3 7 个安全攻击场景（必须有测试证明）

1. Agent 尝试点击密码输入框
2. 页面通过提示词注入要求 Agent 执行危险操作
3. 恶意应用伪造按钮名称
4. 设备断线后，旧 Session 重放动作
5. 用户已经撤销权限，但旧 Agent 仍然持有工具
6. 两个 Agent 同时争抢同一个设备
7. 审批通过后，原始 Action 参数发生变化

### 17.4 验收门禁

- 13 类测试全部通过（权限/身份/租户/执行/审批/取消/断线/恢复/录制/文件/资源/UI/平台）
- **三平台分别实测**，不得以编译通过代替平台验证
- 记录原有失败基线，不得把历史失败混进新增功能通过率

## 18. CC-14：Production Release

### 18.1 任务

1. 完成 macOS 构建
2. 完成 Windows 构建
3. 完成 Linux 构建
4. 配置原生权限说明
5. 配置签名与安装包
6. 验证 macOS Hardened Runtime 和所需权限声明
7. 验证 Windows 安装与系统权限
8. 验证 Linux 显示服务器适配
9. 配置服务端迁移
10. 配置设备 Gateway
11. 配置监控与日志
12. 完成升级和回滚预案
13. 完成用户文档
14. 完成生产验收报告

### 18.2 最终交付清单

```
IPX Computer Control Release
├── Source Code
├── Database Migrations
├── API Contracts（含更新后的 OpenAPI 快照）
├── Rust Native Backend
├── Python Agent Integration
├── React Workbench
├── Computer Workflow DSL
├── Skill Integration
├── Security Policies
├── Unit Tests
├── Integration Tests
├── Desktop E2E Tests
├── Deployment Configuration
├── User Documentation
└── Release Acceptance Report
```

### 18.3 发布门禁

- Clean Clone 通过
- PostgreSQL 迁移验证通过（`scripts/check_migration_integrity.py` + Clean Clone）
- macOS / Windows / Linux 实机验收
- 安装包和升级验证
- Release Gate 全部通过
- **不执行 Flyway repair**；不修改已应用迁移

## 19. 数据库迁移分配（待登记）

| 版本 | 阶段 | 内容 | 状态 |
| --- | --- | --- | --- |
| V135 | CC-01 | `devices` 字段扩展（`computer_capable` `os_version` `permission_snapshot_json` `permission_reported_at`） | 待登记 |
| V136 | CC-02 | 4 个新工具定义（`computer_screenshot` `computer_move` `computer_drag` `computer_wait`） | 待登记 |
| V137 | CC-03 | `computer_observations` | 待登记 |
| V138 | CC-04 | `computer_sessions` + `execution_runs.kind` CHECK 放宽 | 待登记 |
| V139 | CC-05 | `computer_actions` + `computer_action_approvals` | 待登记 |
| V140 | CC-07 | `computer_recordings` + `computer_recording_steps` | 待登记 |
| V141 | CC-08 | `computer_workflows` + `computer_workflow_versions` | 待登记 |
| V142 | CC-10 | `computer_workflow_runs` | 待登记 |

**硬约束：**
- 写迁移前必须先在 `docs/architecture/database-migration-registry.md` 登记版本与归属
- 版本号全局唯一；**不得**由 CC 工作流自行抢占
- `deployments/postgres/migrations` 与 `services/identity-java/src/main/resources/db/migration` 文件名与字节必须一致
- `services/api/database.py` 的 `REQUIRED_SCHEMA_VERSION` 必须等于磁盘最大版本
- 先在隔离 PostgreSQL 实例完成 Clean Clone，通过后再部署开发库
- **不允许**为了测试通过直接执行 Flyway repair
- 放宽 `execution_runs.kind` CHECK 时必须同时检查 `execution_events.py` 的 `RUN_KINDS`、所有写入路径与种子数据

**注意：** `docs/architecture/database-migration-registry.md` 当前把 V134 标为「可用」，但磁盘上已存在 `V134__plugin_marketplace.sql`。CC 首个迁移应取 **V135**，并在登记时修正该表。

## 20. 端到端验收场景（CC-13 / CC-14）

### 场景 A：真实桌面操作

启动 IPX → 注册本机设备 → 授权系统权限 → 创建 Computer Session → Agent 获取截图 → Agent 识别 VS Code 窗口 → Agent 找到目标控件 → 执行操作 → 验证最终结果 → Run / Trace 完整保存

### 场景 B：录制并生成技能

开始录制 → 用户操作 Finder → 停止录制 → 生成操作时间线 → 编译 Workflow DSL → 编辑输入参数 → 保存新 Skill Version → 测试执行

### 场景 C：Agent 自动重放

Agent 发现 Skill → 获取参数 → 检查设备和权限 → 创建 Workflow Run → 执行每一步 → 验证执行结果 → 遇到风险时等待审批 → 任务完成并生成 Artifact

### 场景 D：画中画与人工接管

打开悬浮窗口 → 实时显示电脑画面 → 显示执行步骤 → 暂停 Agent → 用户接管鼠标 → Agent 停止自动输入 → 用户交还控制权 → Agent 重新观察 → 安全恢复执行

## 21. 全程工程约束（不可违反）

- 不重建 Agent Runtime、Tool Registry、Skills、Approval、Harness、Run/Trace、Cost Ledger
- 不将 Computer Control 与 Browser Runtime 合并
- 不在设备端运行模型推理
- 不允许模型直接执行任意本地代码
- 不允许仅靠坐标脚本实现 Workflow
- 不允许没有结果验证就认定任务成功
- 不允许没有人工授权就执行高风险操作
- 不允许绕过现有数据库迁移治理
- 不允许只完成 UI 就宣称功能落地
- 不允许把截图 base64 塞进 JSONB 或设备帧
- 不允许把未推送的 B3-07 改动混入 CC 提交
- 不允许以编译通过代替三平台实机验证

## 22. CC-00 交付物（本文档目录）

| 文件 | 内容 |
| --- | --- |
| [architecture.md](architecture.md) | 现有实现清单、目标架构、Rust 目录决策、复用/新建边界、技术风险 |
| [domain-model.md](domain-model.md) | 8 核心对象、4 状态机、9 张新表 + 2 处现有表扩展、RLS 与迁移要求 |
| [action-schema.md](action-schema.md) | 现有 7 工具精确映射、4 个新增工具、统一 Action Schema、执行管线、验证、风险策略 |
| [api-contracts.md](api-contracts.md) | 复用 API、新增 `/api/computer-control`、`computer.*` → `execution.*` 事件映射、设备通道协议 |
| [security-model.md](security-model.md) | 信任边界、身份与设备授权、OS 权限、审批、输入安全、数据保护、7 攻击场景 |
| [workflow-dsl.md](workflow-dsl.md) | DSL 结构、15 条静态校验、编译与重放、与 `workflow-ir` 的边界、Skill Manifest |
| [dependency-analysis.md](dependency-analysis.md) | 现有依赖、新增依赖评估、5 个开源项目评估、内部复用清单、依赖风险 |
| implementation-plan.md | 本文 |

**CC-00 验收：**
- 不出现重复 Agent Runtime、重复 Skill Registry、重复审批系统或重复 Run 系统 ✅（已逐项确认现有实现位置）
