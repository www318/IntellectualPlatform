# DeepSeek Harness 对 IPX 的借鉴建议

更新日期：2026-12-03
参考项目：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)

## 在 IPX 开源吸收策略中的定位

DeepSeek Harness 是技术研究对象，不是 IPX 的运行时依赖。IPX 只吸收插件依赖解析、可逆生命周期、扩展点语义和配置组合等架构机制，并以 Python 原生实现；不部署 DeepSeek Harness、不拼接 Cordis，也不复制上游源码。该处理方式遵循[开源技术吸收策略](../architecture/open-source-absorption.md)中的 Architecture Adaptation / Native Reimplementation 原则。

当前仓库已经有受这些设计启发的 IPX 原生机制。它们属于 IPX 实现，不等于引入了 DeepSeek Harness 或 Cordis 依赖。

## 结论

IPX 已经有 Harness Kernel、Ports、插件依赖解析、Profile、生命周期管理、类型化 Hook、Native/External Harness 适配器，以及 L1/L2/L3 信任边界。DeepSeek Harness 的主要价值不是再造一套 Agent Loop，而是作为架构研究来源，帮助评估插件系统还可如何改进。

建议：保留 IPX 的 Python Kernel 和现有 API / Run / 审批语义；P1–P4 的插件依赖、Profile、生命周期、类型化 Hook 与诊断工具均已有 IPX 原生实现。下一步先核对这些模块在桌面/API/调度/恢复等产品链路中的实际接线，再根据使用反馈完善诊断和开发体验。不要直接引入 Cordis 或重写 Harness。

## DeepSeek Harness 值得看的机制

| DeepSeek Harness 做法 | 对 IPX 的意义 | 借鉴建议 |
| --- | --- | --- |
| 插件通过 `inject` 声明依赖服务，服务就绪后才启用 | 避免插件加载顺序靠约定，启动失败时能说明缺少什么 | 已在 IPX Manifest / Registry 原生实现必选与可选依赖、依赖闭包、拓扑顺序和缺失依赖诊断 |
| 服务以稳定名称暴露，消费者依赖接口，不导入具体实现 | 降低工具、模型、Agent、RAG 插件互相耦合 | 把现有 Ports 当作服务契约；插件只依赖 Port/Capability ID，不导入其他插件内部模块 |
| 事件具有明确 dispatch 语义；用 waterfall 包裹或短路决策 | 让审核、观测、提示词扩展等横切能力不必修改 Agent 主循环 | 已由 IPX 自己的四个类型化扩展点承载；新增点时继续定义错误与审计语义 |
| 插件注册是可撤销 effect，卸载时清理 listener、timer、资源 | 防止重载、失败启动、配置变更后留下重复监听或后台任务 | 已有作用域化 PluginSession、幂等 dispose、失败回滚和 Run scope 清理 |
| bundle 与 profile 分开：能力包与某种运行组合分层，配置按顺序叠加 | 将“有哪些插件”与“某种运行组合启用哪些插件”分离 | IPX 已有分层 Profile、确定性解析快照和 inspect 诊断；继续核验所有运行入口的接线 |
| 插件声明与 Harness 版本兼容范围 | 避免升级后加载旧插件造成不兼容 | 已在 Manifest 中使用 `compatibility` 并于解析阶段校验 Kernel API 版本 |
| 可查询扩展 API、生成扩展文档和诊断 | Agent 与开发者能发现当前运行可用能力，不靠猜测 | IPX 已有 inspect / validate、契约文档生成和 Port fakes；后续保持与代码同步并核验产品可达性 |
| Agent Loop 可替换，扩展依赖 Agent 公共接口而非默认 Loop | 保持多种 Harness/Agent Runtime 可插拔 | IPX 已有 `AgentPort` 与 `AgentRuntimePort`，继续保持 loop 与产品装配分离 |

DeepSeek 的 Cordis 指南明确采用命名服务、声明式依赖、多个事件 dispatch 模式以及可逆注册；它的插件教程也把卸载清理和依赖等待作为一等机制。[Cordis Primer](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-primer.md) [插件入门](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/develop/basic/index.md)

## IPX 当前实现与剩余工作

### 已吸收并以 IPX 原生代码实现

| 借鉴机制 | IPX 落地位置 | 仓库状态 |
| --- | --- | --- |
| Harness Kernel 契约与 Ports | `services/harness_kernel/contracts.py`、`ports.py`、`engine.py` | 已有稳定契约与注入式 plan/execute 边界 |
| 插件依赖、能力协商、兼容性与 Profile | `registry.py`、`versioning.py`、`profile.py` | 已实现依赖闭包、可选依赖、拓扑顺序、冲突/循环/版本校验和分层解析 |
| 插件作用域和可逆生命周期 | `lifecycle.py` | 已实现失败回滚、逆序释放、幂等 dispose 和 Run scope 清理 |
| 类型化扩展点 | `hooks.py` | 已有四个 Hook、决策类型、执行策略和审计回调 |
| 诊断与开发者工具 | `diagnostics.py`、`testing.py`、`cli/ipx.py` | 已有 inspect、validate、契约文档生成和 Port fakes |
| Harness 运行时适配与信任边界 | `services/agent_runtime/harness.py`、Kernel 规格 | Native/External 等适配器与 L1/L2/L3 信任级别已经区分 |

以上是 IPX 对架构思想的吸收，不代表把 DeepSeek Harness 或 Cordis 引入产品，也不自动证明每个产品入口都已经接通这些能力。

### 后续应关注

1. **实际调用路径验收**：逐一核对桌面端、API、调度和恢复入口，确认它们实际经过 Profile Resolver、生命周期与 Hook；区分底层模块存在和产品功能上线。
2. **装配可解释性**：检查 `harness inspect` 是否能显示每个配置值的来源层、覆盖原因、能力选择和信任级别，并在审计信息中保留解析快照。
3. **开发体验**：保持契约文档与代码同步，提供可运行的最小插件样例、兼容性提示和清晰的错误诊断。
4. **安全边界复核**：确认任何 Profile、Hook 或开发工具都不能让租户注入进程内 entrypoint，也不能绕过 ACL、审批与策略。

依赖解析、Profile、生命周期、类型化 Hook 和诊断工具都有 IPX 原生模块及专项测试；下一步应验证端到端接线和运维可解释性，不要重复实现这些能力。

## 建议架构

```mermaid
flowchart LR
  UI[Desktop / Web / API] --> Facade[IPX Facade]
  Facade --> Profile[Harness Profile Resolver]
  Profile --> Registry[Plugin Registry]
  Registry --> DAG[依赖、版本、能力校验]
  DAG --> Snapshot[Run 装配快照]
  Snapshot --> Kernel[Harness Kernel]
  Kernel --> Ports[稳定 Ports / Typed Extension Points]
  Ports --> Plugins[Built-in Plugins]
  Plugins --> Events[Run Event Stream]
  Kernel --> Store[(Run / Event / Usage Store)]
  Runtime[External / ACP Harness] --> Kernel
  Runtime -. 子进程协议与能力协商 .-> Snapshot
```

配置解析应是确定性的：`IPX 默认 Profile → 工作区/项目 Profile → 用户选择覆盖 → Run 请求中的允许覆盖`。安全策略、租户 ACL 和审批规则不能被插件配置覆盖。完成解析后把有序插件清单、版本、配置摘要和能力协商结果写入 Run Snapshot。

## 实施顺序

### P1：Manifest 依赖与 Profile 解析（已实施）

落地：`services/harness_kernel/contracts.py`（`Requirement`、`compatibility`、`lifecycle_scope`）、`registry.py`（依赖闭包、拓扑排序、循环/版本/重复提供者校验）、`versioning.py`（semver 范围）、`profile.py`（分层 Profile 与解析快照）、`tests/test_plugin_resolution.py`。

- 给 Manifest 增加 `requires`、`optional_requires`、`compatibility`、`lifecycle_scope`。
- 校验重复 key、缺失依赖、版本不匹配、循环依赖、能力冲突。
- Profile 只描述插件与配置，不含 Python entrypoint；内置 entrypoint 继续由代码白名单绑定。
- 输出确定的解析顺序和可读错误，例如：`ipx.rag.knowledge -> requires retriever:knowledge，但当前 Profile 未提供`。

### P2：插件生命周期和作用域（已实施）

落地：`services/harness_kernel/lifecycle.py`（`start_session` / `PluginSession.dispose` / `PluginHost` / `run_plugin_scope`）、`tests/test_plugin_lifecycle.py`。

- 定义 `Plugin.start(context) -> disposer`，disposer 可重复调用且只清理一次。
- 区分 application scope、workspace scope、run scope；Run 专属的 listener、临时文件、子进程和订阅必须随 Run 结束释放。
- 插件启动失败时逆序回滚已启动插件；停止时先停止消费者，再停止其依赖。
- 配置热更新先解析新 Profile，通过后再切换；失败时保留旧实例。

### P3：有限的类型化扩展点（已实施）

落地：`services/harness_kernel/hooks.py`（`ExtensionPoint` / `HookRegistry` / `HookRunner`、四种 payload、`HookDecision`、审计回调）、`tests/test_harness_hooks.py`。

- 先从需求明确的少数点开始：`run.before_start`、`tool.before_execute`、`tool.after_execute`、`answer.before_emit`。
- 区分只读观察器、按序变换器、授权决策器；授权决策由 Kernel Policy/Approval 控制，普通插件不得绕开。
- 每个扩展点写明输入输出版本、顺序规则、超时、异常行为和审计事件。
- 普通业务优先调用 Port；只有跨能力横切逻辑才使用事件，不要把所有调用都变成 event bus。

### P4：发现、诊断与开发者工具（IPX 原生实现已落地）

落地：`services/harness_kernel/diagnostics.py`（`inspect_harness` / `validate_manifest` / `render_docs`）、`services/harness_kernel/testing.py`（Port fakes）、`cli/ipx.py`（`harness inspect`、`harness docs`、`plugin validate`）、`tests/test_harness_diagnostics.py`。

- `ipx harness inspect <profile>`：显示插件顺序、依赖、能力来源、配置覆盖来源和信任级别。
- `ipx plugin validate <manifest>`：静态校验 Manifest、JSON Schema、兼容范围和权限。
- 文档从代码契约生成，包含 Port、扩展点、事件语义和示例插件。
- 增加最小插件模板及 mock Port，令插件可独立做契约验证。

DeepSeek 把 bundle 与 profile 分开，并通过有序配置层组合 Profile；IPX 已用自己的 Profile Resolver 实现原生配置组合。可继续对照其来源组织方式改进可解释性，但保留 IPX 自己的存储和安全模型。[Bundle / Profile 文档](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/develop/basic/publish.md)

## 不建议照搬

- **不要迁移到 Cordis/TypeScript**：IPX Kernel 在 Python，现有部署边界、端口和业务适配已经成形；跨语言移植只会扩大维护面。借鉴思想，必要时用 JSON Schema/OpenAPI/JSONL 描述跨进程契约。
- **不要让模型动态写入并执行插件代码**：DeepSeek 的动态扩展实验不应自动映射成 IPX 的租户能力。IPX 维持 L1 无代码、L2 白名单内置、L3 受控子进程边界。
- **不要把 Harness 运行器和插件概念混在一起**：Native/ACP/Claude 是执行运行时或传输适配器；Retriever、Tool、Context 是能力插件。分别建模，通过 Profile 装配。
- **不要为了“插件化”把稳定函数改造成海量事件**：接口稳定、调用链可追踪优先；横切扩展才用 hook。
- **不要照搬其实现细节/实验性能力**：重点学习架构机制并逐项验证；具体 API、依赖和安全属性以 IPX 自身的威胁模型为准。

## 已实现机制的持续验收

- Profile 解析对同一输入始终生成相同的插件顺序和快照（已有专项测试；继续作为回归要求）。
- 缺依赖、版本不兼容、重复能力提供者和循环依赖都会在 Run 创建前失败，并给出可操作诊断。
- 插件启动失败不会留下半注册状态；重复卸载不会重复释放或报错。
- Run 结束、取消和恢复时，Run scope 资源均能正确清理/重建；审批恢复不重新规划已冻结的计划。
- 租户配置无法添加进程内 entrypoint，也无法覆盖策略、ACL 或审批决策。
- `inspect` 能解释插件来自哪里、为什么被启用、提供了什么、依赖什么、配置由哪层覆盖；检查桌面/API/调度/恢复入口是否能使用该诊断。

## 参考

- [DeepSeek Harness 仓库](https://github.com/deepseek-ai/deepseek-harness)
- [Cordis Primer：服务、依赖、事件与可撤销 effect](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/cordis-primer.md)
- [插件入门：apply、自动清理与依赖声明](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/develop/basic/index.md)
- [Bundle 与 Profile：插件包和运行组合](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/develop/basic/publish.md)
- [Core 包组：稳定 Agent API 与可替换默认 loop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/README.md)
- [IPX Harness Kernel 规格](../specs/ipx-harness-kernel/spec.md)
