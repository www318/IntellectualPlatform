# 开源技术吸收策略

更新日期：2026-11-29
状态：已采纳，替代「把开源项目整体部署进 IPX」的集成方式

## 1. 原则

开源项目是**技术研究对象**，不是 IPX 的运行时依赖。IPX 只吸收算法、数据结构、
设计模式与经过验证的工程约束，接口、数据模型、权限、计费与业务规则由 IPX 自己
定义。目标是形成 IPX 原生的 Document IR、Retrieval Core、Model Core、Agent Core
与 Workflow Core，而不是拼装一个 Dify/RAGFlow 的替代品。

四种吸收方式：

| 模式 | 含义 | 适用场景 | IPX 示例 |
|---|---|---|---|
| Algorithm Porting | 理解算法后独立实现 | 版面分析、阅读顺序、表格结构 | `packages/document_intelligence` |
| Component Extraction | 提取组件边界与接口设计 | Provider Adapter、Fallback 链 | Model Core（规划中） |
| Architecture Adaptation | 借鉴产品/架构机制 | 应用配置、发布、Prompt 版本 | App Management（规划中） |
| Native Reimplementation | 用 IPX 技术栈重写核心 | 高性能检索、RRF/重排 | Rust/C++ 引擎（已有基础） |

## 2. 吸收流程（每个项目必须走完）

```text
许可证与安全审查
  → 源码结构与调用链分析（记录 commit）
  → 定位核心算法与可移植边界
  → 依赖与模型权重评估
  → 写 IPX 适配设计（接口、数据模型、降级）
  → 独立实现（clean-room，不复制受版权保护的表达）
  → 单元测试 + 与上游行为对比
  → 集成测试 / 压测 / 回滚开关
  → 合并并登记来源
```

### 2.1 来源登记（每个被吸收的能力都要有）

- 上游仓库、commit、文件路径与许可证；
- 吸收方式：算法参考 / 接口借鉴 / 代码复用（默认禁止，需单独审批）；
- IPX 实现位置、修改记录、上游版本与安全公告跟踪方式；
- 对比测试与性能数据；
- 回滚开关（环境变量或配置）。

许可证边界：只借鉴思想并独立实现，与复制、修改源代码是两件事。复制代码必须
保留版权声明并满足许可证（含附加条款）；无法确认时默认不复制，只写设计文档。

## 3. 项目定位与优先级

| 优先级 | IPX 组件 | 主要参考 | 吸收内容 | 状态 |
|---|---|---|---|---|
| P0 | Document Intelligence | MinerU、Docling | 版面、阅读顺序、表格、文档 IR | Phase 1 已落地 |
| P1 | Retrieval Core | RAGFlow、Haystack | 结构感知分块、父子块、查询扩展、重排 | 设计阶段 |
| P2 | Model Core | LiteLLM | Provider Registry、路由、Fallback、用量 | 已有简化实现 |
| P3 | Agent Core | LangGraph | State、Checkpoint、Interrupt | 已有执行器，待补状态模型 |
| P4 | App Management | Dify | 应用配置、Prompt 版本、发布 | 未开始 |
| P5 | Identity Integration | Keycloak | OIDC/SSO 对接（不替换 Java 签发方） | 未开始 |
| P6 | Observability | OpenTelemetry | Trace/Metrics 语义约定 | 已有接入 |
| P7 | Connector SDK | n8n | 触发器/动作抽象、凭据引用 | Webhook 已有 |

### 3.1 第二批：Connector Hub（2026-11-29）

| 优先级 | 研究对象 | 吸收内容 | IPX 实现方式 | 状态 |
|---|---|---|---|---|
| P0 | Onyx | 连接器能力拆分、检查点、失败模型 | 原生 SDK 接口设计 | Phase 1 |
| P0 | Airbyte CDK | Stream/Slice、游标、per-stream state | `cursor` + 每资源 checksum | Phase 1 |
| P0 | Meltano/Singer | bookmark、进度标记、失败不推进 | `SyncState` + 状态检查点 | Phase 1 |
| P1 | rclone | size/mtime + hash 两段比较、删除语义 | 文件连接器 | Phase 1 |
| P2 | Nango | OAuth/Token 刷新、连接记录 | 独立 Auth Manager（未实现） | 规划 |
| P2 | Debezium | 日志 CDC、offset、outbox router | 复用 outbox；外部库 CDC 后置 | 规划 |

研究与设计：[项目研究](../research/connector-projects-study.md)、
[Connector Hub 设计](connector-hub.md)。

### 3.2 Agent Harness 插件组合机制（2026-12-03）

| 研究对象 | 吸收内容 | IPX 原生实现 | 状态 |
|---|---|---|---|
| DeepSeek Harness / Cordis | 声明式依赖、服务契约、配置 Profile、可逆插件生命周期、类型化扩展点、开发者诊断 | `services/harness_kernel` 的 Registry、Profile、Lifecycle、Hooks、Diagnostics；不引入上游运行时依赖或源码 | 核心机制已实现；继续核验产品入口接线与运行边界 |

专项分析：[DeepSeek Harness 对 IPX 的借鉴建议](../research/deepseek-harness-ipx-adoption.md)。遵循本策略：只研究架构和机制，由 IPX 原生实现；不部署 DeepSeek Harness/Cordis，不复制上游实现。

## 4. 与 WP13 的关系

WP13 从「部署九个开源项目」调整为「长期技术吸收计划」：

| 工作包 | 研究对象 | 提取能力 | 交付物 |
|---|---|---|---|
| WP13.1 | MinerU | Layout、OCR、表格识别 | IPX Document Intelligence |
| WP13.2 | Docling | Document IR、Pipeline | IPXDocumentIR |
| WP13.3 | RAGFlow | Chunking、Retrieval | IPX Retrieval Core |
| WP13.4 | LiteLLM | Provider、Router | IPX Model Core |
| WP13.5 | LangGraph | Checkpoint、State | IPX Agent Core |
| WP13.6 | Dify | App、Prompt、Publish | IPX App Management |
| WP13.7 | Keycloak | OIDC、SSO | Identity Integration |
| WP13.8 | OpenTelemetry | Trace、Metrics | IPX Observability |
| WP13.9 | n8n | Connector 设计 | IPX Connector SDK |

已经实现的 HTTP Adapter（`services/api/parsers`、`services/eventbus` 等）保留为
**过渡后端**：它们验证了协议与运维边界，但不作为最终架构。新能力优先进
`packages/`，由 IPX 自己的接口暴露。

## 5. 代码组织约定

```text
packages/
  document_intelligence/     # 原生文档理解（已落地）
  retrieval_core/            # 规划：结构感知分块、父子块、重排
  model_core/                # 规划：Provider Registry、Router、Budget
  agent_core/                # 规划：State、Checkpoint、Approval
  connector_core/            # 规划：触发器、动作、凭据引用
```

`packages/` 是可复用库，不是微服务；服务层（`services/`）负责编排、持久化与
对外 API。组件不得反向依赖某个具体服务。

## 6. 许可证登记

| 项目 | 许可证 | 注意点 |
|---|---|---|
| MinerU | Apache-2.0 + 附加条款 | 在线服务需显著标注；MAU/营收达到阈值需商业授权 |
| Docling | MIT | 可直接参考；模型权重另行确认 |
| LiteLLM | MIT | 镜像版本需固定 |
| RAGFlow | Apache-2.0 | 模型/向量库依赖另行确认 |
| LangGraph | MIT | — |
| Dify | Apache-2.0 + 附加条款 | 多租户 SaaS、品牌标识等有额外限制，商用前逐条核对 |
| Keycloak | Apache-2.0 | 仅对接 OIDC，不替换 Java 身份签发 |
| OpenTelemetry | Apache-2.0 | — |
| n8n | Sustainable Use License | 内部使用免费，对外分发/托管需核对 |
| Haystack | Apache-2.0 | 仅离线评测参考 |
| Onyx | MIT（`ee/` 为企业许可） | 只参考开源部分；企业版权限同步不复制 |
| Airbyte CDK | MIT | 只借鉴 Stream/State 机制，不引入协议 |
| Meltano SDK | Apache-2.0 | 只借鉴 state/bookmark |
| rclone | MIT | 只借鉴比较与删除语义，不调用其引擎 |
| Nango | Elastic License 2.0 | 自托管功能受限；未接入 |
| Debezium | Apache-2.0 | 未接入，计划作为独立 CDC 服务 |

> 本表是工程提示，不构成法律意见。复制代码前必须由负责人核对当时的许可证
> 原文与上游 NOTICE。
