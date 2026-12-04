# KG-13 API 契约（KG-13-02 已实现部分）

集成层接口，**不暴露图谱底层数据库操作**。所有接口的租户身份来自 JWT 与
已按租户建立的数据库连接；Graph 读取一律经过 `graph_acl`。

## 1. 映射治理接口（仅租户管理员）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/knowledge-graph/memory-links` | 映射列表；支持 `status`、`memory_id`、`entity_id`、`limit`、`offset` |
| GET | `/api/knowledge-graph/memory-links/{link_id}` | 单条映射（含实体与记忆摘要） |
| POST | `/api/knowledge-graph/memory-links` | 手工建立映射，**始终 `PENDING`** |
| POST | `/api/knowledge-graph/memory-links/{link_id}/confirm` | `PENDING → CONFIRMED` |
| POST | `/api/knowledge-graph/memory-links/{link_id}/reject` | `PENDING → REJECTED` |
| POST | `/api/knowledge-graph/memory-links/{link_id}/revoke` | `PENDING/CONFIRMED → REVOKED` |
| POST | `/api/knowledge-graph/memory-links/candidates` | 把非歧义候选落成 `PENDING` 映射 |

请求体：

```jsonc
// POST /api/knowledge-graph/memory-links
{
  "memory_id": "uuid",
  "entity_id": "uuid",
  "link_type": "MANUAL",        // EXACT | ALIAS | SEMANTIC | CONTEXTUAL | MANUAL
  "confidence": 0.9,            // 可选，映射匹配程度（非事实可信度）
  "evidence_ref": "uuid",       // 可选，entity_relation_evidence.id
  "matched_value": "IPX 项目",
  "reason": "人工关联"
}

// POST .../confirm | reject | revoke
{ "reason": "审核意见" }

// POST /api/knowledge-graph/memory-links/candidates
{ "memory_id": "uuid", "limit": 10, "reason": "auto candidate" }
```

映射对象：

```jsonc
{
  "id": "uuid", "tenant_id": "uuid",
  "memory_id": "uuid", "entity_id": "uuid",
  "link_type": "MANUAL", "confidence": 1.0,
  "status": "PENDING",
  "match_basis": "manual", "matched_value": "IPX 项目",
  "evidence_ref": null,
  "created_by": "uuid",
  "created_at": "iso", "updated_at": "iso",
  "superseded_by": null,
  "entity": { "id": "uuid", "name": "IPX 项目", "entity_type": "term", "status": "ACTIVE" },
  "memory": { "id": "uuid", "kind": "project", "status": "active", "content": "…" }  // 仅管理员视图
}
```

## 2. 候选解析（记忆所有者或管理员）

`GET /api/knowledge-graph/memory-links/candidates?memory_id=<uuid>&limit=10`

```jsonc
{
  "memory_id": "uuid",
  "items": [{
    "entity_id": "uuid", "name": "IPX 项目", "entity_type": "term", "status": "ACTIVE",
    "link_type": "EXACT", "match_basis": "name", "matched_value": "IPX 项目",
    "confidence": 1.0,
    "ambiguous": true,             // 同名多实体：必须人工消歧
    "redirected_from": "uuid"      // MERGED 实体被归一到规范实体时保留原引用
  }]
}
```

只解析不写库；`ambiguous=true` 的候选不会被自动创建映射。

## 3. 双向查询（C7 权限边界）

| 方法 | 路径 | 权限与过滤 |
|---|---|---|
| GET | `/api/memories/{memory_id}/entities` | 仅记忆所有者或管理员；实体必须通过 `graph_acl`，不可见实体直接过滤 |
| GET | `/api/knowledge-graph/entities/{entity_id}/memories` | 实体不可见 → 404；**只返回调用者自己拥有**的记忆 |

## 4. 错误语义

| 场景 | 状态码 |
|---|---|
| 对象不存在 / 跨租户 / 实体已撤销 / 记忆不可关联 | 404（不泄露存在性） |
| 非法 `link_type` / `confidence` / 状态迁移 | 422 |
| 已存在有效映射 | 409（服务层幂等返回，数据库层兜底） |
| 非管理员访问治理接口 | 403 |
| 访问他人记忆 | 403 |

## 5. KG-13-03 Provenance 接口

| 方法 | 路径 | 权限 |
|---|---|---|
| POST | `/api/knowledge-graph/memory-provenance` | 仅租户管理员 |
| POST | `/api/knowledge-graph/memory-provenance/{provenance_id}/revoke` | 仅租户管理员 |
| GET | `/api/memories/{memory_id}/provenance` | 记忆所有者或管理员 |
| GET | `/api/knowledge-graph/entities/{entity_id}/provenance` | 实体必须可见；只返回调用者自己的记忆 |

```jsonc
// POST /api/knowledge-graph/memory-provenance
{
  "memory_id": "uuid",
  "source_type": "CONVERSATION",   // MEMORY | CONVERSATION | RUN | DOCUMENT | GRAPH_EVIDENCE
  "source_id": "uuid",
  "source_version": 2,             // 可选
  "relation_type": "EXTRACTED_FROM",
  "extraction_method": "llm",      // rules | llm | manual | import
  "extraction_run_id": "uuid",
  "excerpt": "原始摘录或安全摘要",
  "reason": "登记来源"
}
```

来源记录视图（读取时逐条重新校验来源访问权）：

```jsonc
{
  "id": "uuid", "memory_id": "uuid",
  "source_type": "DOCUMENT", "source_id": "uuid", "source_version": 1,
  "relation_type": "EXTRACTED_FROM", "extraction_method": "manual",
  "status": "ACTIVE",
  "source_exists": true,     // 来源对象是否仍然存在
  "accessible": false,       // 调用者是否有权访问来源
  "valid": true,             // status=ACTIVE 且来源存在
  "source_label": "",        // 仅在 accessible 时返回
  "excerpt": ""              // 仅在 accessible 时返回
}
```

语义要点：

- 重复登记幂等；`source_version` 变化时旧行置 `SUPERSEDED` 并写 `superseded_by`，历史保留。
- 撤销只改状态（`REVOKED`），不物理删除。
- 来源被删除后 `source_exists=false`、`valid=false`，不再作为有效引用。
- 摘录属于来源内容：**只有有权访问来源时才返回**，Provenance 本身不授予访问权限。
- Conversation / Run / Memory 属于用户私有数据，仅所有者可访问，管理员也不例外；
  Document 走既有 Document ACL（管理员在租户内可见），Graph Evidence 走 `graph_acl`。

错误：伪造或跨租户来源 → 404；非法类型/状态迁移 → 422；访问他人记忆 → 403。

审计动作：`knowledge_graph.memory_provenance.create` / `.revoke`。

## 6. 审计

所有写操作写 `kg_governance_audit`：

```
knowledge_graph.memory_link.create / confirm / reject / revoke / candidates
knowledge_graph.memory_provenance.create / revoke
```

（映射的 `target_type='memory_entity_link'`，来源的 `target_type='memory_provenance'`。）

## 7. KG-13-04 Temporal 接口

| 方法 | 路径 | 权限 |
|---|---|---|
| GET | `/api/knowledge-graph/temporal/query?valid_at&known_at&entity_id&limit` | 实体必须可见；Memory 仅返回自己的 |
| GET | `/api/memories/{memory_id}/history` | **仅所有者**（管理员同样 403） |
| GET | `/api/knowledge-graph/entities/{entity_id}/history` | 实体必须可见；Memory 仅返回自己的 |
| GET | `/api/knowledge-graph/entities/{entity_id}/temporal-diff?start_time&end_time` | 实体必须可见 |

统一条目结构与时间语义（`[from, to)`）见 `kg-13-temporal-model.md`。
错误：实体不可见 / 跨租户 → 404；访问他人记忆历史 → 403。

## 8. 未实现（后续阶段）

验证状态（13-05）、冲突（13-06）、晋升（13-07）、同步与对账（13-08）、
Context Bundle 扩展（13-09）尚未提供接口；本文档不预先承诺未完成端点。
