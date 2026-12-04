# KG-13 统一实体身份与映射设计（KG-13-01 / 13-02）

## 1. 核心决策

- **Graph 身份唯一**：企业实体只存在于 `entities`，Memory 不创建第二套实体主键。
- **显式映射**：Memory 与 Entity 通过 `memory_entity_links` 关联，映射本身可审计、可撤销。
- **映射不等于事实**：映射只说明“这条记忆与该实体相关”，不代表记忆内容已被企业验证。
- **权限不放大（C7）**：读取自己的 Memory 不等于可以读取该实体、关系或证据；两边权限独立校验。

## 2. 映射类型与状态

`link_type`：`EXACT`（名称精确）、`ALIAS`（别名）、`SEMANTIC`（向量语义）、
`CONTEXTUAL`（上下文共现）、`MANUAL`（人工关联）。

`status` 与状态机：

```
            +--------------------+
            |      PENDING       |  (自动候选 / 人工提交，默认起点)
            +--------------------+
               |            |
     confirm   |            |  reject
               v            v
         CONFIRMED      REJECTED
               |
     revoke    |            supersede（被新映射替代）
               v            v
           REVOKED      SUPERSEDED
```

规则：

- 新建映射**永远从 `PENDING` 开始**，不存在自动 `CONFIRMED`。
- `REJECTED / REVOKED / SUPERSEDED` 保留历史行，不物理删除。
- 同一 `(tenant_id, memory_id, entity_id)` 在 `PENDING` 或 `CONFIRMED` 下唯一（部分唯一索引）。
- 重复创建请求保持幂等：命中已有有效映射时直接返回该映射。

## 3. 候选召回与决策（13-01-03）

```
Memory Content
     |
     v
Entity Candidate Extraction（名称 / 别名 / 类型）
     |
     v
Candidate Retrieval（精确、别名、语义）
     |
     v
Entity Resolution（MERGED 归一、RETIRED 拒绝）
     |
     v
Mapping Decision
```

| 情况 | 处理 |
|---|---|
| 唯一精确匹配（ACTIVE 实体） | 建立 `PENDING` 映射，`link_type=EXACT`，`confidence=1.0` |
| 多个精确匹配（同名不同类型） | 全部标记 `ambiguous`，只允许人工确认，不自动推荐唯一答案 |
| 只有别名匹配 | `link_type=ALIAS`，`confidence=0.9` |
| 只有语义匹配 | `link_type=SEMANTIC`，`confidence=min(0.85, similarity)`，必须人工审核 |
| 没有匹配 | 保持未映射，不产生记录 |
| Entity 已合并（`MERGED`） | 解析到 `merged_into_id` 规范实体，映射记录保留原引用与 `match_basis` |
| Entity 已撤销（`RETIRED`） | 拒绝建立新映射 |

禁止事项：

- 不能仅凭向量相似度把两个企业实体视为同一实体（语义匹配只产生**待审映射**）。
- 不能跨租户建立映射（复合外键 + 服务层双重校验）。
- 不能对已撤销实体建立新映射。

## 4. 置信度语义（与 KG-13-05 对齐）

| 字段 | 含义 |
|---|---|
| `memory_confidence` | 记忆抽取/保存时的置信度（`agent_memories.confidence`） |
| `mapping_confidence` | Memory 与 Entity 的**匹配程度**（`memory_entity_links.confidence`） |
| `fact_confidence` | 事实提取/评估置信度（`fact_candidates.confidence` / `entity_relations.confidence`） |
| `verification_status` | 事实是否经过验证（KG-13-05 引入） |

UI 与 API 不得把 `mapping_confidence` 展示为“事实可信度”。

## 5. 服务层契约（13-02）

`services/knowledge_graph/memory_integration/`：

| 模块 | 职责 |
|---|---|
| `errors.py` | `MappingError` 及其子类（跨租户、实体不可用、记忆不可用、重复映射） |
| `models.py` | `MappingCandidate`、`MemoryEntityLink` 数据结构 |
| `repository.py` | 纯 SQL 读写，不含业务判断 |
| `entity_resolver.py` | 候选召回（精确 / 别名 / 语义）与实体归一 |
| `mapping_policy.py` | 状态机、类型与置信度规则、幂等与冲突判断 |
| `mapping_service.py` | `MemoryEntityMappingService`：解析、建映射、确认、拒绝、撤销、查询、审计 |

`MemoryEntityMappingService` 方法（与仓库现有同步风格一致，使用 `db` 连接）：

```
resolve_candidates(db, tenant_id, memory_id, limit=10) -> list[MappingCandidate]
create_candidates(db, tenant_id, memory_id, actor_id) -> list[MemoryEntityLink]
create_mapping(db, tenant_id, memory_id, entity_id, link_type, *, actor_id, confidence=None, evidence_ref=None, reason="")
confirm_mapping(db, tenant_id, mapping_id, actor_id, reason="")
reject_mapping(db, tenant_id, mapping_id, actor_id, reason="")
revoke_mapping(db, tenant_id, mapping_id, actor_id, reason="")
list_links(db, tenant_id, *, memory_id=None, entity_id=None, status=None, limit, offset)
get_link(db, tenant_id, mapping_id)
```

- 租户身份来自可信执行上下文（`db` 已按租户连接 + 复合外键），调用方不能通过参数伪造租户。
- 所有写操作写 `kg_governance_audit`（`action=knowledge_graph.memory_link.*`）。

## 6. KG-13-02 验收标准

- 同名不同实体不误合并（歧义标记）。
- 别名可正确匹配。
- 跨租户映射全部拒绝（数据库与服务层双重）。
- 已撤销实体不能建立新映射。
- 重复请求幂等。
- 实体合并后历史映射仍可追溯（`merged_into_id` 归一 + 原引用保留）。
- 真实 PostgreSQL 测试通过。
