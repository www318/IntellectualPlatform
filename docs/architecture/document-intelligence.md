# IPX Document Intelligence 设计

更新日期：2026-11-29
状态：Phase 1 已实现（代码 + 单元测试）
参考：[MinerU 源码研究](../research/mineru-source-study.md)、
[开源技术吸收策略](open-source-absorption.md)

## 1. 目标

让 IPX 拥有自己的文档理解层：

- 统一中间表示 `IPXDocumentIR`，解析器可替换，分块/嵌入/引用不感知上游；
- 先用确定性文本层与结构化规则，视觉/OCR 只做兜底；
- 表格保持行列结构，标题保持层级，阅读顺序可回算页码；
- 所有增强都有开关、置信判断与回退，不引入不可控的模型依赖。

非目标（本阶段）：

- 不训练版面/OCR 模型，不打包模型权重；
- 不支持扫描件默认 OCR（需要渲染器 + OCR 引擎，默认关闭）；
- 不做公式转 LaTeX（保留文本，接口预留）；
- 不替换现有摄取链路（Phase 2 再接入，现已通过开关接入）。

## 2. 模块结构（已实现）

```text
packages/
  document_intelligence/
    ir.py            # IPXDocumentIR：Document / Page / Element / BBox
    layout.py        # 标题、段落合并、页眉页脚、XY-cut 阅读顺序
    tables.py        # 文本层表格检测（多空格列）
    normalizer.py    # IR → 规范文本 / Markdown，元素偏移
    chunker.py       # 结构感知分块 + 父子块
    ocr.py           # OCR 协议、Tesseract 适配、PDF 渲染入口
    pdf/
      text_layer.py  # pypdf 文本层 → 行（字号、字体、归一化 bbox）
    analyzer.py      # PDF → IR 编排，OCR 兜底

scripts/document_ir.py  # 检查工具：json / markdown / text / chunks
tests/test_document_intelligence.py
```

## 3. IPXDocumentIR

坐标：左上角原点、0~1 归一化、`(x0, y0, x1, y1)`。元素类型：

```text
doc_title, heading, paragraph, list, table, figure, formula,
caption, footnote, header, footer, page_number, code, reference, unknown
```

示例：

```json
{
  "document_id": "policy",
  "source": "policy.pdf",
  "metadata": {"parser": "ipx-native", "page_count": 1},
  "pages": [{
    "number": 1,
    "width": 612,
    "height": 792,
    "elements": [
      {"type": "doc_title", "page": 1, "order": 1,
       "bbox": [0.12, 0.09, 0.7, 0.13], "text": "采购管理制度", "level": 1},
      {"type": "table", "page": 1, "order": 2,
       "bbox": [0.1, 0.3, 0.9, 0.5],
       "rows": [["车型", "本品", "非本品"], ["A8", "15000", "10000"]]}
    ]
  }]
}
```

约束：

- `BBox` 构造即校验（范围、正面积）；
- 标题层级 1~6；表格必须有 rows 或 Markdown 文本；
- `Document.validate()` 检查页码、order 唯一性与空标题/空表；
- `to_dict/from_dict` 可持久化，便于把 IR 存进 PostgreSQL JSONB。

## 4. 处理流程

```text
PDF bytes
  → pypdf 文本层（行、字号、字体、bbox）
  → 逐页：
      表格检测（多空格列，消费对应行）
      → 标题/页眉页脚/页码分类
      → 段落合并（字号、垂直间距、缩进、跨栏断开）
      → XY-cut 阅读顺序
  → 跨页页眉页脚重复判定
  → OCR 兜底（仅文本层为空，且配置了引擎与渲染器）
  → Document IR
```

### 4.1 标题与段落

- 编号规则：`第X章` → 1，`第X节`/`一、` → 2，`1.1` → 3（最多 6）；
- 字号规则：相对正文字号的 1.5/1.25/1.12 倍映射到 1/2/3 级；
- 文档标题：首页、靠上、字号 ≥ 正文 1.5 倍、非编号；
- 段落合并：字号突变、垂直间距、首行缩进、跨栏（bbox 不重叠）都触发断开；
- 中文拼接不插空格，英文保留空格，英文行尾连字符合并。

### 4.2 阅读顺序

XY-cut 递归：

1. 先找覆盖所有块的纵向空隙（≥ 页面宽度 3.5%）；全宽标题会阻止误分栏；
2. 找不到纵向切分时找横向空隙（≥ 页面高度 0.8%），先上后下；
3. 叶子节点按 `(y0, x0)` 排序。

已验证：全宽标题 + 双栏正文 → 标题、左栏、右栏。
已知边界：不规则杂志版式、跨栏图表可能排序错误；后续可替换为模型排序，
接口不变。

### 4.3 表格

文本层表格的判定条件：

- 连续行，每行≥3 个多空格分隔单元（或 Markdown 管道行）；
- 行数≥2、列数稳定（±1）、非空单元比例≥50%；
- 至少一个数值列或首行像表头；
- 过滤目录式点线与超长单元。

表格整块保留，不按行切分；表格内文本不会再进入正文段落。

### 4.4 OCR（可选）

- `OcrEngine` 协议 + `TesseractOcrEngine`（TSV 解析、置信度过滤、中文不加空格）；
- PDF 渲染通过 `pdftoppm`（poppler）；未安装时明确报错，不静默跳过；
- 只有文本层为空的页面才触发；失败保留空页并记录日志。

## 5. 结构化分块与父子块

`chunk_document()` 输出：

```python
Chunk(
  text, start, end, page_start, page_end,
  heading_path, parent_index, chunk_index, kind,  # kind: parent | text | table
)
```

- 标题建立章节树，`heading_path` 记录层级路径；
- 正文按 `target_chars` 切分，优先在段落/句子边界断开，保留 `overlap`；
- 表格整块成 chunk（`kind="table"`），不切断行；
- 父块按 `parent_chars` 聚合子块，子块 `parent_index` 指向父块；
- 所有 `start/end` 都对应 `render_text()` 的规范文本，可直接回算原文位置。

这与 RAGFlow 的 Parent-Child 思路一致，但实现基于 IPX 自己的 IR 与偏移，
不依赖其存储格式。

## 6. 与现有摄取链路的接入（Phase 2，已实现）

`services/ingestion_worker/pipeline.py` 通过 `IPX_DOCUMENT_IR` 选择路径：

| 值 | 行为 |
|---|---|
| `off`（默认） | 保持原解析 + 固定字符分块 |
| `auto` | 优先 IR；失败记录告警并回退旧路径 |
| `native` | 强制 IR；失败则文档标记 failed |

IR 路径：

1. PDF 且对象存储可读 → `analyze_pdf`；TXT/Markdown 或连接器 PDF（无原文件）
   → `analyze_text`；
2. `render_text()` 的规范文本写回 `documents.content`，IR 写入
   `documents.ir_json`（V028）；
3. `chunk_document()` 生成 parent/text/table 块，写入
   `document_chunks.chunk_kind` 与 `parent_chunk_index`（V028）；
4. parent 块不写向量、不进词法索引；child 块写 Qdrant/ES/BM25；
5. 检索 `load_chunks` 排除 parent；命中 child 后 `attach_parent_context`
   回填 `parent_text`，`model_gateway.answer._context` 优先使用父章节，引用仍指向 child；
6. 页码来自 IR chunk 的 `page_start/page_end`，不再依赖“文本完全一致”的
   pypdf 页范围推断；
7. 回滚：`IPX_DOCUMENT_IR=off` 立即回到旧路径，无需改数据。

验收指标（golden PDF 集）：阅读顺序一致率、表格单元格 F1、Recall@5/MRR、
页码正确率、单页耗时与峰值内存。

## 7. 许可与来源

- 只参考 MinerU/Docling 的公开算法与架构，不复制代码；
- MinerU 许可证是 Apache-2.0 + 附加条款（在线服务需标注，规模阈值需商业授权），
  详见研究文档；
- OCR 使用系统 tesseract（Apache-2.0），不打包语言模型；
- 所有参考实现、commit 与结论记录在 `docs/research/`，新增能力必须按
  [吸收策略](open-source-absorption.md)登记来源。

## 8. 当前验证

```bash
pytest -q tests/test_document_intelligence.py tests/test_ingestion_pipeline.py
python3 scripts/document_ir.py some.pdf --format markdown
python3 scripts/document_ir.py some.pdf --chunks
```

已覆盖：IR 往返与校验、双栏阅读顺序、标题分类与段落合并、文本层表格、
父子块偏移、OCR TSV 解析与置信过滤、空文本层 OCR 兜底、跨页页眉页脚判定、
合成 PDF 端到端、文本 IR、IR 摄取与 parent/child 落库。
