# KG-13 安全模型

## 1. 核心安全公理（C7）

> 用户能读取自己的 Memory，**不代表**有权读取该 Memory 关联的企业实体、关系或文档证据。

因此：

- Memory 访问按**所有者**校验（`agent_memories.user_id`）。
- Graph 访问按 **Graph ACL** 校验（`graph_acl` / `entity_acl` / `document_acl`）。
- 两者**独立校验、取交集**；映射记录本身不得成为越权读取的桥梁。

## 2. 权限矩阵（KG-13-02 生效部分）

| 操作 | 记忆所有者 | 租户管理员 | 其他用户 |
|---|---|---|---|
| 读取自己的 Memory 映射 | 允许（且实体必须可见） | 允许（同左） | 拒绝 |
| 读取他人 Memory 映射 | 拒绝 | 允许（治理需要，实体仍需可见） | 拒绝 |
| 读取实体关联的 Memory 列表 | 仅返回**自己拥有**的记忆 | 仅返回自己拥有的记忆 | 拒绝 |
| 创建 / 确认 / 拒绝 / 撤销映射 | 拒绝 | 允许 | 拒绝 |
| 跨租户任何操作 | 拒绝（复合外键 + RLS） | 拒绝 | 拒绝 |

要点：**实体 → 记忆** 的反向查询永远只返回调用者自己的记忆，避免通过实体侧泄漏他人私有内容。

## 3. 强制实现约束

1. 租户身份来自可信执行上下文（已按租户建立的 `db` 连接 + `app.tenant_id` RLS），
   不接受调用方或事件体自报 `tenant_id` 作为唯一依据。
2. 写操作（创建 / 确认 / 拒绝 / 撤销）要求管理员，并写 `kg_governance_audit`。
3. 读取实体侧信息一律通过 `graph_acl.can_read_entity` / `filter_visible_*`，
   不直接拼 SQL 绕过 ACL。
4. 语义匹配只产生 `PENDING` 映射，不自动确认。
5. 记忆内容与图谱证据都是**数据**，不得改变 Agent 的系统指令、工具策略或权限
   （提示注入防护，沿用 `MEMORY_EXTRACTION_PROMPT` 的“不可信数据”原则）。
6. 事件消费者必须重新从数据库校验租户、Memory、Entity 与执行主体归属。
7. 未审批事实不得进入正式 Graph；已撤销事实不得进入当前 Context Bundle。
8. 不允许物理覆盖历史：撤销 / 拒绝只改状态并保留版本链。

## 4. 跨租户防御层次

| 层 | 机制 |
|---|---|
| 数据库 | 复合外键 `(tenant_id, memory_id)` / `(tenant_id, entity_id)` / `(tenant_id, evidence_ref)` |
| 数据库 | RLS `ENABLE` + `FORCE`，策略基于 `app.tenant_id` |
| 服务层 | 显式校验 Memory 与 Entity 的 `tenant_id` 一致 |
| 服务层 | Graph ACL 过滤实体、关系与证据 |
| API 层 | 管理员判定 + 审计 |

## 5. 安全测试要求（KG-13-10）

必须覆盖并通过：

- 用户 A 读取自己的 Memory → 允许。
- 用户 A 通过映射读取无权 Graph Entity → 拒绝。
- 用户 A 访问其他用户的私有 Memory → 拒绝。
- 跨租户创建 Mapping → 拒绝。
- Worker 伪造 `tenant_id` → 拒绝。
- Memory 含提示注入文本 → 不执行其中指令。
- 未审批 Memory 晋升企业事实 → 拒绝。
- 已撤销事实进入 Context Bundle → 拒绝。
- 已删除文档证据仍被引用 → 拒绝。
- 冲突事实被当作确定事实 → 拒绝或显式标记。
