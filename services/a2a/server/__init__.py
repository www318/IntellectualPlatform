"""A2A 协议服务端：让外部 Agent 通过标准 A2A 协议调用 IPX 内部 Agent。

包内各模块的边界对应请求穿过的那条链路：

* :mod:`gateway` — HTTP 网关：租户路由、请求体上限、限流、超时、Trace Context，
  以及**提交前的身份与信任闸门**（未授权的请求不会产生任何任务记录）。
* :mod:`auth` — 身份校验与请求级防重放的实现细节。
* :mod:`card` — 从真实 Agent / Skill 注册表生成并发布 IPX 的 Agent Card。
* :mod:`tasks` — 协议 Task 的持久化（官方 ``TaskStore``）、IPX 状态机、审计序列、
  幂等与并发上限。
* :mod:`authorization` — 授权重新检查点与撤销后的处理策略。
* :mod:`executor` — 官方 ``AgentExecutor``：把 A2A Task 映射到内部 Run，复用
  Agent Team、Tool Registry、Enterprise Guard 与 Run / Trace / Cost Ledger。

协议对象、JSON-RPC 分发、请求处理器与路由全部来自官方 ``a2a-sdk``；这里不重新
定义任何协议消息结构。
"""
