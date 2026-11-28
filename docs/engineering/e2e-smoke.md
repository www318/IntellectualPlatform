# Connector → Retrieval 端到端冒烟

更新日期：2026-11-29
状态：已在本地 Compose 实跑通过

## 目的

验证一条真实生产切片，而不是 fake 测试：

```text
edge(18000) → API → filesystem Connector → DatabaseSink
  → documents / document_acl
  → ingestion（解析、分块、embedding）
  → Qdrant + PostgreSQL chunks
  → /knowledge-bases/{id}/query
  → 引用返回
```

覆盖：注册租户、创建知识库、数据源 CRUD、增量同步、ACL 落库、
摄取索引、混合检索、引用、清理；可选小负载。

## 前置条件

```bash
docker compose -f deployments/compose/compose.yaml --profile core up -d
curl -fsS http://127.0.0.1:18000/api/health
curl -fsS http://127.0.0.1:6333/healthz
```

API 镜像需要包含当前代码（`packages/` 与 `services/`）。

## 运行

```bash
python3 scripts/e2e_smoke.py
python3 scripts/e2e_smoke.py --load 30 --concurrency 5
make e2e-smoke
```

脚本行为：

1. 通过 edge 注册一个随机租户；
2. 创建知识库；
3. 用 `docker cp` 把一个 Markdown 文件写入 API 容器的 `/app/data/e2e-*`；
4. 创建 `filesystem` 数据源，ACL 只授予当前管理员；
5. 触发同步，断言 `added=1`；
6. 查询并断言引用里有 `handbook.md`、ACL 记录存在；
7. 可选发起 N 次查询，打印 p50/p95/max；
8. 默认清理文档与数据源。

## 最近一次结果

```text
sync: discovered=1 added=1 failed=0 duration≈0.45s
answer mode: extractive
citations: 1 (handbook.md)
records: 1 acl=[user: <admin>]
load: 30 requests / 5 concurrent / 0 errors
p50≈1.78s  p95≈1.90s  max≈1.91s
cleanup: done
```

## 解释与限制

- 当前 Compose 的 API 未配置 `IPX_CHAT_*`，因此回答是摘录模式；这不影响
  检索/引用链路验证。配置模型后可复跑观察 LLM 模式。
- 使用 hash embedding 与 Qdrant；Elasticsearch 默认未启用，词法为本地 BM25。
- 默认 `IPX_DOCUMENT_IR=off`，本冒烟验证的是旧分块路径；IR 路径由
  `tests/test_ingestion_pipeline.py` 覆盖。下一步可在 Compose 设置
  `IPX_DOCUMENT_IR=native` 后复跑，观察摄取耗时与引用页码。
- ACL 只验证了正例（管理员可读）；负例（其他用户不可读）由
  `tests/test_document_acl.py` 覆盖。
- 这是冒烟+小负载，不是容量测试；正式压测应独立环境、独立数据集。

## 下一步

1. 配置真实 `IPX_CHAT_*`，确认 `answer.mode=llm`。
2. 把 `IPX_DOCUMENT_IR` 设为 `native` 复跑，对比摄取耗时与引用。
3. 加入故障注入：停 Qdrant、停 RabbitMQ、重启 ingestion-worker，验证降级与恢复。
4. 把同一脚本扩展到 1k 文档与并发 20，形成容量基线。
