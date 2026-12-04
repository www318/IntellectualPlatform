# IPX Computer Control · 依赖与开源分析（CC-00）

> 依赖 [architecture.md](architecture.md)。
> 遵循 `docs/architecture/open-source-absorption.md` 的标准化流程：**许可证审查 → 源码分析 → 核心能力提取 → IPX 原生适配实现 → 测试验证**。
> 遵循项目硬约束：**不得整体部署集成外部开源项目**；必须区分「可直接作为依赖复用」与「只能借鉴设计」。

## 1. 现有依赖（已验证，禁止重复引入）

### 1.1 `desktop/runtime/Cargo.toml`（`ipx-local-runtime`）

| 依赖 | 版本 | 用途 | CC 是否需要 |
| --- | --- | --- | --- |
| `clap` | 4（derive, env） | CLI 参数 | 不变 |
| `futures-util` | 0.3 | WebSocket 流 | 不变 |
| `serde` / `serde_json` | 1 | 序列化 | 不变 |
| `sha2` | 0.10 | 摘要 | 不变 |
| `thiserror` | 2 | 错误类型 | 不变 |
| `tokio` | 1（io-util, macros, net, process, rt-multi-thread, signal, sync, time） | 异步运行时 | 不变 |
| `rustls` | 0.23（ring, std, tls12） | TLS | 不变 |
| `tokio-tungstenite` | 0.24（rustls-tls-webpki-roots） | WSS | 不变 |
| `tracing` / `tracing-subscriber` | 0.1 / 0.3 | 日志 | 不变 |
| `core-foundation` | 0.10（macOS） | CF 类型 | 不变 |
| `core-foundation-sys` | 0.8（macOS） | CF FFI | 不变 |
| `tempfile` | 3（dev） | 测试 | 不变 |

**关键事实：** 该 crate **没有** objc2、core-graphics、accessibility、windows、x11、image、screenshot 等 crate。AX 与 CGEvent 全部通过手写 `extern "C"` 声明 + `dlsym` 实现（`computer_use.rs` 的 `mod imp`）。

### 1.2 `desktop/src-tauri/Cargo.toml`

| 依赖 | 版本 | 用途 |
| --- | --- | --- |
| `reqwest` | 0.12（json, rustls-tls） | HTTP |
| `objc2` | 0.6.5 | Objective-C 桥接 |
| `objc2-foundation` | 0.3.2 | Foundation |
| `objc2-vision` | 0.3.2 | **OCR（`VNRecognizeTextRequest`）** |
| `keyring` | 3.6（windows-native） | Windows 凭据 |

**关键事实：** OCR 能力已存在于 `src-tauri`，位于 `desktop/src-tauri/src/workspace/files.rs`（用 `VNImageRequestHandler` + `VNRecognizeTextRequest` 处理**图片文件**）。CC 需要的是**屏幕** OCR，不是文件 OCR。

### 1.3 Python 侧

| 能力 | 状态 |
| --- | --- |
| Temporal | 已集成（`requirements.txt` / `pyproject.toml`；`services/workflow_engine/` `services/team/` `services/browser_runtime/` `services/connector_hub/`） |
| FastAPI | 现有 |
| `httpx` | 现有（`device_tools.py`） |

## 2. CC 需要新增的依赖

### 2.1 Rust（`desktop/runtime`）

| 能力 | 候选方案 | 评估 |
| --- | --- | --- |
| **截图采集（macOS）** | ScreenCaptureKit（`objc2-screen-capture-kit`）或 CoreGraphics `CGWindowListCreateImage` | **需先验证**。ScreenCaptureKit 是现代方案但需要 `objc2` 系列 crate（当前 runtime 未引入）；`CGWindowListCreateImage` 可沿用现有手写 `extern "C"` 模式，依赖面更小 |
| **截图采集（Windows）** | Windows Graphics Capture | 需 `windows` crate（当前未引入） |
| **截图采集（Linux）** | X11 / Wayland 对应后端 | 需评估；现有非 macOS 走 `agent-desktop` CLI |
| **图像编码** | `image` crate 或平台原生（ImageIO / WIC） | PNG/JPEG 编码；需控制内存 |
| **OCR（屏幕）** | 复用 `objc2-vision`（已在 src-tauri 验证） | 需决定是否把依赖从 src-tauri 移到 runtime，或在 runtime 侧新增 |
| **图像缩放** | `image` crate 的 `resize` | 用于 `max_width` 控制 |

**决策原则（避免依赖膨胀）：**

1. 优先沿用**现有手写 `extern "C"` 模式**（`computer_use.rs` 已证明可行），仅在 API 复杂度超出可控范围时引入 crate。
2. 若必须引入 `objc2` 系列，需评估与 `src-tauri` 的版本一致性（`objc2 0.6.5` / `objc2-foundation 0.3.2` / `objc2-vision 0.3.2`）。
3. 图像处理依赖必须支持 `#![forbid(unsafe_code)]` 之外的安全使用，且不得引入 GPL/SSPL 许可组件。
4. 新增依赖必须记录许可证与用途（沿用 `open-source-absorption.md` §6 登记表）。

### 2.2 Python（`services/computer_control/`）

| 能力 | 候选 | 说明 |
| --- | --- | --- |
| 领域模型 | `pydantic`（现有） | 与现有 API 一致 |
| 状态机 | 自实现 | 不引入外部状态机库 |
| DSL 解析 | `PyYAML`（若用 YAML）或直接 JSONB | DSL 存 JSONB；YAML 仅用于文档示例 |
| Temporal | 现有 `temporalio` | 复用 |

**决策：不新增 Python 第三方依赖。** CC 的 Python 层是编排与领域逻辑，复用现有栈即可。

### 2.3 前端

| 能力 | 候选 | 说明 |
| --- | --- | --- |
| 实时事件 | 现有 `desktop/src/app/realtime/` | 复用（B3-07-04-06/07 已提交） |
| 流程可视化 | 现有设计系统组件 | 不引入新图表库，除非现有组件无法满足 |
| 截图预览 | 原生 `<img>` + 预签名 URL | 不引入图像处理库 |

## 3. spec 提到的开源项目评估

**审计结论：以下项目均未在当前仓库中被引入或依赖。** 评估基于公开信息，实施前必须由负责人逐个核对当时的许可证原文、上游维护状态与 API 兼容性。

| 项目 | spec 建议借鉴 | 当前仓库状态 | 建议 |
| --- | --- | --- | --- |
| **UI-TARS Desktop** | 多模态电脑操作 → Observation / Planner | **未引入** | **只借鉴设计，不引入代码。** 理由：其多模态方案与 IPX「设备侧不运行模型推理」的硬约束冲突；且项目记忆明确禁止整体集成外部开源项目 |
| **OpenAdapt** | 录制、编译、回放 → Recorder / Workflow | **未引入** | **只借鉴设计。** 录制/编译/回放的**语义**（事件捕获 → 语义提升 → 重新定位重放）值得借鉴；其实现绑定自身运行时 |
| **computer-use** | Rust 桌面控制 → Native Backend | **未引入** | **不引入。** IPX 已有 2269 行自研 macOS 原生实现（`computer_use.rs`），引入会造成两套原生控制代码 |
| **Nova** | Rust 原生控制接口 → Device Adapter | **未引入** | **不引入。** 同上；且现有 `agent-desktop` 已覆盖 Windows/Linux |
| **Playwright** | 浏览器自动化 → Browser Runtime | **已存在**（`services/browser_runtime/`） | **不属 CC 范围。** CC 与 Browser Runtime 是独立子系统 |
| **agent-desktop** | — | **已引入**（Apache-2.0，非 macOS 后端） | 现有依赖。`docs/desktop-local-runtime.md` 已登记：`npm install --global agent-desktop`，或设 `IPX_AGENT_DESKTOP_BIN` |

### 3.1 许可证登记（待负责人核对）

需在 `docs/architecture/open-source-absorption.md` §6 登记表补录：

| 项目 | 许可证（待核对） | 注意点 |
| --- | --- | --- |
| UI-TARS Desktop | 待核对 | 若含模型权重，需单独确认权重许可 |
| OpenAdapt | 待核对 | 需确认是否含非商用限制 |
| computer-use | 待核对 | 仅借鉴，不引入 |
| Nova | 待核对 | 仅借鉴，不引入 |
| agent-desktop | Apache-2.0（已登记于 `desktop-local-runtime.md`） | 现有依赖；升级需重新核对 |

**硬约束：** 复制代码前必须由负责人核对当时的许可证原文与上游 NOTICE。本表是工程提示，不构成法律意见。

## 4. 内部复用清单（禁止重建）

| 能力 | 复用位置 | 禁止 |
| --- | --- | --- |
| Agent Runtime | `services/agent_runtime/` | 不新建 |
| Tool Registry | `tool_definitions` / `agent_tool_bindings`（V013） | 不新建 |
| Skills | `skill_definitions`（V032）/ `skill_versions`（V033）/ `agent_skill_bindings`（V102） | 不新建 |
| Approval | `tool_approvals`（V013）+ `approval_gate.py` | 不新建 |
| Harness | `services/harness_kernel/` + `services/harness_plugins/` | 不新建 |
| Run/Trace | `execution_runs`（V047）+ `run_events`（V048）+ `execution_events.py` | 不新建 |
| Cost Ledger | `model_prices` / `cost_entries` / `budgets`（V056） | 不新建 |
| Device Gateway | `services/device_gateway/` | 不新建 |
| 事件 SSE | `routers/runs.py` | 不新建 |
| OpenAPI 契约 | `contracts/openapi/ipx-api-v1.json` + `scripts/export_openapi.py` | 不新建 |
| 迁移治理 | `migration-governance.md` + `database-migration-registry.md` + `check_migration_integrity.py` | 不绕过 |
| 桌面外壳 | `desktop/src/app/shell/` + `modes.ts` | 不新建导航系统 |
| OCR | `objc2-vision`（`src-tauri`） | 不引入第二套 OCR |
| 工作区边界 | `desktop/runtime/src/workspace.rs` `Workspace::resolve` | 不放宽 |

## 5. 依赖风险

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| **截图依赖未验证** | ScreenCaptureKit / Windows Graphics Capture / X11 均未在当前仓库验证 | CC-02 第一步必须是依赖可行性验证，不通过则调整方案 |
| **OCR 依赖位置** | `objc2-vision` 在 `src-tauri` 而非 `runtime` | 需决定迁移或双份；双份会造成版本漂移 |
| **非 macOS 后端是外部 CLI** | `agent-desktop` 不在仓库内，依赖用户环境安装 | 三平台必须实机验证；不得以编译通过代替 |
| **帧大小上限** | `MAX_FRAME_BYTES = 2_000_000`；截图不可能走帧 | 必须走对象存储；不得突破上限 |
| **工具结果预算** | `IPX_TOOL_MAX_RESULT_BYTES = 262144` | Observation Bundle 必须分片或走 artifact 引用 |
| **网关单实例** | 连接只存在于持有 WebSocket 的进程内 | CC 不得引入需要多副本的能力 |
| **新增 crate 的许可证** | 图像处理 crate 需审查 | 禁止 GPL/SSPL；记录到登记表 |
| **objc2 版本一致性** | `src-tauri` 用 `objc2 0.6.5` | runtime 若引入需对齐版本 |

## 6. 依赖引入流程（每个新依赖必须走完）

1. **许可证审查** — 核对许可证原文与 NOTICE；禁止 GPLv3 / SSPL 等限制分发的组件
2. **源码分析** — 确认 API 兼容性与维护状态
3. **核心能力提取** — 明确「直接作为依赖」还是「只借鉴设计」
4. **IPX 原生适配实现** — 接入 IPX 统一接口规范
5. **测试验证** — 单元测试 + 实机验证
6. **登记** — 记录来源、许可证、修改记录与测试结果（`docs/architecture/open-source-absorption.md` §6）

**硬约束：** 不得整体部署集成 MinerU、RAGFlow、Dify、LiteLLM 等开源项目；不得把完整指南库一次性塞入 Agent 上下文。
