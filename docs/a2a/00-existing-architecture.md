# A2A-00 现有架构审计

本文是 A2A 子系统落地前的复用边界说明：哪些能力直接复用、哪些必须新增、哪些禁止重复实现。
结论以仓库现状为准，不以设计文档的设想为准。

## 一、可直接复用的能力

| 能力 | 现有实现 | A2A 如何复用 |
| --- | --- | --- |
| 内部多 Agent 委派 | `services/agent_runtime/delegation.py`、`delegation_policy.py`、`delegation_limits.py`，入口 `POST /api/agents/{parent_agent_id}/delegate` | 不改造。A2A 只在委派目标上增加「远程」这一种，父子运行血缘仍由现有引擎维护 |
| 运行与追踪 | `agent_runs`、`execution_runs`、`run_events`（V047）、`services/api/execution_events.py` | 远程任务通过映射表关联内部 Run，不新建第二套运行记录 |
| 身份 | `services/api/security.py` 只验签，签发唯一来源为 Java Identity | 内部 JWT 不外传；跨组织令牌在身份阶段单独实现 |
| 多租户隔离 | `services/api/database.py` 的 `set_tenant_context` + 表级 RLS（`tenant_isolation` 策略） | 所有 `a2a_*` 表沿用同一套 RLS 模板 |
| Schema 管理 | Flyway，迁移在 `deployments/postgres/migrations`，版本号全局唯一 | 新增迁移必须同步到 `services/identity-java/src/main/resources/db/migration`，否则 `tests/test_schema_version.py` 失败 |
| 出站安全 | `services/web_search/security.py`（协议、端口、凭据、逐跳 DNS 校验） | Agent Card 发现直接复用，不另写一套 SSRF 规则 |
| 审计 | `services/api/audit_log.py` 的 `record_event` / `record_security_event` | A2A 管理操作写同一张 `audit_logs`，不新建审计表 |
| 对象存储 | `services/api/object_storage.py`（RustFS） | Artifact 阶段复用，不引入第二套文件存储 |

## 二、必须新增的能力

| 能力 | 状态 |
| --- | --- |
| 协议对象基线（Agent Card 解析、校验、哈希、实质性指纹） | 已实现：`services/a2a/protocol.py`，基于官方 `a2a-sdk` |
| 受控 Agent Card 发现 | 已实现：`services/a2a/discovery.py` |
| Agent Registry（登记、Card 版本、健康、组织归属） | 已实现：`services/a2a/registry.py` + `V118__a2a_registry.sql` |
| 组织身份、OAuth 客户端、凭证引用与轮换、入站令牌校验 | 已实现：`services/a2a/identity.py`、`services/a2a/oauth.py` + `V121__a2a_identity.sql` |
| Trust Center（组织/Agent/Skill 授权、数据共享、审批、撤销） | 已实现：`services/a2a/trust.py` + `V122__a2a_trust.sql` |
| A2A Server / Client、Task 生命周期、Artifact 交换 | 未实现（后续阶段） |
| 治理：配额、成本、远程用量 | 未实现（后续阶段） |

## 三、禁止重复实现

- 不把内部 Agent Team 改造成远程 HTTP 调用。
- 不自研协议消息结构：Message / Part / Task / Artifact 一律使用官方 SDK 的协议对象。
- 不新建独立的身份签发路径、独立的审计表、独立的文件存储。
- 不把远端 Task ID 当作内部 Run ID。

## 四、当前边界（必须如实对外）

- IPX **尚未发布**任何 Agent Card：协议服务端不存在，发布 Card 等于宣称不存在的端点。
  Agent Card 发布与 A2A 协议端点一起在后续阶段落地。
- 已登记的外部 Agent 一律处于 `discovered` 状态。登记只代表「记下来了」，不代表可委派。
- 信任策略存在不等于可以调用：`trust.evaluate` 是唯一的授权判断入口，但在 A2A Server
  与 Task Runtime 落地之前，没有任何链路会真正发起跨组织调用。
- 授权判断是读操作，撤销与判断之间存在时间窗。撤销**立即**对后续判断生效；
  「判断通过之后、任务真正执行之前策略被撤销」的处理属于 Task Runtime 阶段，
  届时必须在任务状态迁移时重新判断，不能只在提交时判断一次。
- 令牌不做缓存，因此不存在「撤销后仍命中旧缓存」的窗口。
- 因此 [A2APage.tsx](../../desktop/src/app/pages/A2APage.tsx) 仍应保持「规划中」，直到协议服务端、
  信任策略与跨租户测试全部通过。
