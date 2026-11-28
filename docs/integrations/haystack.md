# Haystack 检索对照

## 用途

把 Haystack 生态作为**离线基线**：在同一份数据上比较当前整文档 BM25 与分块
BM25 的 Recall@k / MRR / 延迟，为是否引入更复杂检索器提供证据。平台运行时
不依赖 Haystack，也不把它加入 `requirements.txt`。

## 代码位置

| 文件 | 作用 |
|---|---|
| `scripts/retrieval_benchmark.py` | 数据集加载、指标计算、两种策略对照 |
| `services/api/retrieval.py` | 被对照的 `search()` 与 `bm25_rank()` |

## 用法

```bash
python3 scripts/retrieval_benchmark.py
python3 scripts/retrieval_benchmark.py --dataset eval.json --k 5 --json
```

数据集格式（JSON）：

```json
{
  "documents": [{"id": "d1", "filename": "handbook.md", "content": "..."}],
  "queries": [{"question": "年假几天", "relevant": ["d1"]}]
}
```

JSONL 也可以：每行是 `{"question": ..., "relevant": [...]}`，可附带
`documents` 字段。

## 指标

- `recall_at_k`：前 k 个结果覆盖的相关文档比例。
- `mrr`：第一个相关结果排名的倒数。
- `p50_ms`：单次检索延迟中位数。

## 接入 Haystack

若要用 Haystack retriever 做对照，把它输出的文档 id 适配成
`[{"document_id": ...}]`，直接调用 `evaluate()` 即可复用指标与报告格式；
不需要改动脚本的其余部分。

## 许可

Haystack（Apache-2.0）。本仓库不分发其代码，仅提供可选的对照夹具。

## 验证

```bash
pytest -q tests/test_retrieval_benchmark.py
```
