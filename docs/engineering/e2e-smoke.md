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

Compose 的项目目录是 `deployments/compose`，不会自动读取仓库根的 `.env`。
真实模型/嵌入配置要用 `--env-file .env` 传入（`make infra-up` 已处理），
否则 `IPX_CHAT_*` 为空，回答会停留在摘录模式。

API 镜像需要包含当前代码（`packages/` 与 `services/`），改代码后
`up -d --build` 重建。

## 运行

```bash
python3 scripts/e2e_smoke.py
python3 scripts/e2e_smoke.py --load 30 --concurrency 5
python3 scripts/e2e_smoke.py --fault-qdrant --load 10 --concurrency 3
make e2e-smoke
```

脚本行为：

1. 通过 edge 注册一个随机租户；
2. 创建知识库；
3. 用 `docker cp` 把一个 Markdown 文件写入 API 容器的 `/app/data/e2e-*`；
4. 创建 `filesystem` 数据源，ACL 只授予当前管理员；
5. 触发同步，断言 `added=1`（`dispatch` 模式只写文档与 outbox，不阻塞在索引上）；
6. 轮询文档状态直到 `indexed`，失败则直接报错；
7. 查询并断言引用里有 `handbook.md`、ACL 记录存在；
8. 可选发起 N 次查询，打印 p50/p95/max；
9. `--fault-qdrant` 时停止 Qdrant，再查一次并断言仍有引用，随后恢复并等健康；
10. 默认清理文档与数据源。

`--fault-qdrant` 直接操作本机 Docker，只能在开发机上跑，不适合 CI。

## 最近一次结果

环境：`IPX_DOCUMENT_IR=native`、`bge-m3`（1024 维，Ollama）、
Elasticsearch 词法、Qdrant 向量、DeepSeek 真实回答。

```text
sync: discovered=1 added=1 failed=0 duration_ms=10
index status=indexed chunks=1
answer mode=llm citations=1 (handbook.md)
records: 1 acl=[user: <admin>]
load: 10 requests / 3 concurrent / 0 errors
p50≈1.24s  p95≈1.57s  max≈1.57s
cleanup: done
E2E SMOKE PASSED
```

同步只负责发现变更并写 outbox，索引由 ingestion-worker 异步完成；1 篇文档的
同步耗时从内联模式的约 3 秒降到 10ms。200 篇实测同步 0.45s、全部索引 35s
（约 5.7 篇/秒）；1000 篇同步 4s、全部索引 155s（6.44 篇/秒）。瓶颈是逐篇
embedding，Elasticsearch 已改为自动刷新，不再逐篇等待。`IPX_DOCUMENT_IR=native`
由 worker 在异步索引时按 IR 路径处理，验证方式与默认路径相同。

## 解释与限制

- 回答模式取决于配置：`IPX_CHAT_*` 或 `IPX_LLM_PROVIDER=litellm` 任一可用时
  为 `llm`，模型报错或返回空文本时自动回退 `extractive`。注意
  `IPX_LITELLM_BASE_URL` 不能有默认值，否则客户端会误判为启用了 LiteLLM 网关。
- IR 路径已验证：`documents.ir_json` 非空，`document_chunks.chunk_kind` 为
  `parent` + `text`，父块不进索引，检索命中子块后回填 `parent_text`。
- 词法索引必须写真实 `chunk_index`：IR 子块前面有未索引的父块，若按列表位置
  写入，Elasticsearch 命中会因 key 对不上被丢弃，Qdrant 停机时降级为空。
- ACL 只验证了正例（管理员可读）；负例（其他用户不可读）由
  `tests/test_document_acl.py` 覆盖。
- 这是冒烟+小负载，不是容量测试；正式压测应独立环境、独立数据集。

## 下一步

1. 停 RabbitMQ、重启 ingestion-worker，验证消息重投与死信。
2. 把同一脚本扩展到 1k 文档与并发 20，形成容量基线。
3. 用 golden 文档集对比 `IPX_DOCUMENT_IR=off|native` 的检索质量，再决定默认值。
