# 最小知识图谱

## 用途

不引入图数据库，用 PostgreSQL 存实体与文档关联，为检索提供**一跳邻居扩展**：
命中片段所属文档若与其他文档共享实体，就把邻居文档中最相关的片段追加到结果尾部。

## 数据模型（Flyway V025）

| 表 | 含义 |
|---|---|
| `entities` | 租户内实体（默认 `entity_type='term'`） |
| `document_entities` | 文档 ↔ 实体，带权重 |
| `entity_relations` | 显式关系；当前为空，保留给后续抽取器 |

三张表都启用 `FORCE ROW LEVEL SECURITY`，策略与其余业务表一致
（`app.tenant_id`），并授权 `ipx_app`。迁移同时同步到 Java 资源目录。

## 代码位置

| 文件 | 作用 |
|---|---|
| `services/api/graph_index.py` | 实体抽取（中文 2–4 字窗口 + 拉丁词）、幂等落库 |
| `services/api/graph_retrieval.py` | 共享实体邻居查询、`expand_hits()` |
| `services/api/hybrid_retrieval.py` | rerank 之后调用扩展 |
| `services/ingestion_worker/pipeline.py` | 索引成功后 best-effort 写实体 |

## 开关

```bash
IPX_GRAPH_ENABLED=true                 # 写入实体
IPX_GRAPH_RETRIEVAL_ENABLED=true       # 检索时扩展邻居
IPX_GRAPH_MAX_ENTITIES=64
IPX_GRAPH_NEIGHBORS=20
IPX_GRAPH_EXPANSION_HITS=2
```

写入与读取独立开关：可以只落库观察规模，确认后再打开检索扩展。

## 行为

- 邻居只取同一知识库、状态为 `indexed` 的文档，排除已命中文档。
- 追加片段带 `retrieval.graph=true` 与 `score_breakdown.graph=true`，调用方可
  区分普通召回与图谱扩展。
- 扩展失败（SQL 异常、无邻居）原样返回基础结果，不影响主检索。
- 实体抽取是启发式：不做实体消歧、不抽关系、不支持多跳；这是刻意的边界。

## 风险

- 短文档共享常见词可能带来弱相关邻居；用 `IPX_GRAPH_EXPANSION_HITS` 限制数量，
  并在评测中对比开关前后的 Recall/MRR。
- 实体表会随文档量增长；按租户删除文档时由外键级联清理。

## 验证

```bash
pytest -q tests/test_graph_retrieval.py tests/test_contracts.py
```
