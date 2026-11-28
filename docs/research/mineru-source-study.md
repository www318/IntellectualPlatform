# MinerU 源码研究

- 上游：`https://github.com/opendatalab/MinerU`
- 研究 commit：`097de7f63f54722c9b805ee1c9a14a0c5b02e078`（2026-11-18）
- 许可证：**Apache-2.0 + 附加条款**（`LICENSE.md`）。附加条款要求：在线服务
  需显著标注使用 MinerU；MAU 超过 1 亿或月营收超过 2000 万美元需单独商业授权。
  不是 AGPL。本文只记录算法与架构观察，**未复制上游代码**。
- 依赖观察：PDF 底层能力（`PDFDocument`、表格恢复 `recover_table_region`、几何
  工具）来自独立库 `docvortex>=0.6.24,<0.7`；模型侧使用 ONNX Runtime，可选
  PyTorch；因此「整库移植」并不现实，也不必要。

## 1. 整体调用链

```text
analyze_pdf(file_bytes, effort, parse_mode)
  ├─ _prepare_analysis
  │    ├─ docvortex.PDFDocument(bytes)
  │    ├─ parse_mode: auto → document.classify() → txt | ocr
  │    └─ HybridLocalModelContext（layout/ocr/table/formula 模型）
  ├─ process_pdf_windows（按 64 页窗口）
  │    ├─ 渲染页面为 PIL/ndarray
  │    ├─ layout_model.batch_predict（PP-DocLayoutV2）
  │    ├─ 表格方向分类与旋转
  │    ├─ 原生文本表格优先恢复（txt + medium/high）
  │    ├─ 构建 VL 风格 layout blocks
  │    ├─ high/xhigh：VLM 生成正文；其余：OCR det → rec
  │    └─ 公式、表格、印章后处理
  └─ _build_pdf_analysis_result
       ├─ _normalize_pdf_model_list（几何与内容规范化）
       └─ extract_layout_geometry（页几何、裁图方向）
```

关键文件：

| 阶段 | 文件 |
|---|---|
| 文档级编排 | `mineru/backend/analysis/pdf/pipeline.py` |
| 窗口与阶段顺序 | `mineru/backend/analysis/pdf/window.py` |
| 版面块与坐标 | `mineru/backend/analysis/pdf/layout.py`、`normalization.py` |
| OCR | `mineru/backend/analysis/pdf/ocr.py`、`mineru/model/ocr/db_postprocess.py` |
| 表格 | `mineru/backend/analysis/pdf/tables.py` |
| 标题层级 | `mineru/backend/postprocess/title_leveling.py` |
| 版面模型后处理 | `mineru/model/layout/pp_doclayout_v2_base.py` |

## 2. 值得吸收的设计

### 2.1 分级努力（effort）与降级

`flash / medium / high / xhigh` 控制「用多少模型」：

- `flash`：快速文本路径；
- `medium/high`：layout 小模型 + OCR/VLM + 原生文本表格；
- `xhigh`：VLM 为主，layout 只做标题拆分与几何参考。

IPX 不需要一次训练四个模型，但应保留同一思想：**先用确定性文本层，失败或置信
不足才升级到视觉/OCR**。这比「所有 PDF 一律走大模型」更便宜，也更容易回滚。

### 2.2 原生文本表格优先

`tables.py::_apply_native_txt_table_priority` 的顺序值得直接借鉴：

1. layout 先给出表格区域；
2. 对每个区域先尝试从 PDF 文本/矢量几何恢复 HTML 表格
   （`recover_table_region`，由 docvortex 提供）；
3. 成功则写回表格内容，并删除区域内部被重复识别的文本块与公式块；
4. 复杂表（嵌套、跨行跨列、内容冲突）标记 `complex_reasons`，退回模型识别；
5. 统计 `accepted / complex_fallbacks / rejected / errors` 便于评估。

这解决了一个常见问题：文本层明明有表格结构，却被 OCR/VLM 重新识别成错行。
IPX 的 `packages/document_intelligence/tables.py` 采用同样的「先结构化文本、
后视觉兜底」顺序，但实现是独立的多空格列检测，不依赖 docvortex。

### 2.3 规范化与几何校验

`normalization.py` 在进入下游前做四件事：

- 只保留白名单字段（`type/bbox/content/angle/score/sub_type/cell_merge`），
  防止上游私有字段泄漏到稳定格式；
- bbox 统一到 0~1，拒绝 NaN/Inf、退化框；
- 空正文或完全无几何的文本块直接丢弃；
- 公式定界符转换为 inline span，标题必须已分类（未分类直接报错）。

IPX 的 IR 采用相同策略：`BBox` 构造即校验，`Document.validate()` 在分块前跑一遍，
避免坏几何进入检索层。

### 2.4 阅读顺序

MinerU 的版面模型除了类别还输出 **order logits**（`_get_order_seqs` 对
`order_logits` 做 sigmoid 取序），即阅读顺序由模型学习。IPX 没有现成模型，
因此在 `layout.py` 用 XY-cut 近似：全宽标题先切断横向区域，再在双栏区域按
纵向间隙分列，列内自上而下。差别是：模型能处理不规则版式，XY-cut 对复杂
杂志版式会退化；这是 Phase 1 的已知边界。

### 2.5 页眉页脚与标题层级

- 页眉页脚：layout 类别 + 页面上下半区规则（`_reclassify_header_footer_by_page_half`）；
- 标题层级：文档标题固定 1 级，段落标题用 LLM 分级，但严格要求
  「覆盖全部索引、值在 2~6、不得改写标题文本」，失败保留原层级。

IPX Phase 1 先用字体/编号/位置规则做标题层级，并用「跨页重复」判定页眉页脚；
LLM 分级留作可选增强，必须带同样的严格校验与失败回退。

### 2.6 表格/公式/文本去重

原生表格被接受后会删除其内部文本块与公式块；否则同一内容会在表格和正文里
各出现一次，污染检索。IPX 的 `analyze_page` 也从段落行集合中移除已被表格消费
的行，保持同样的一致性。

## 3. 不吸收的部分

| 部分 | 原因 |
|---|---|
| `docvortex` 的 PDF 几何/表格恢复实现 | 独立库，直接依赖会把 IPX 绑到其 API |
| 模型权重与 ONNX 推理栈 | 体积大、硬件要求高；IPX 通过可选引擎接口接入 |
| 64 页窗口调度 | 当前 IPX 单文档规模小；需要时再加，不预先复杂化 |
| LLM 标题分级的提示词原文 | 属于上游表达；IPX 只借鉴「严格 JSON 校验 + 失败保留」机制 |
| 上游代码片段 | 许可证允许使用但需满足附加条款；IPX 选择独立实现以降低耦合 |

## 4. 对 IPX 的直接结论

1. 先做 **IPXDocumentIR**，所有解析器（原生、OCR、MinerU/Docling HTTP）都收敛到它。
2. 表格识别优先用文本层结构，视觉模型只做兜底；不要把 OCR 当默认路径。
3. 版面/阅读顺序先用确定性算法，保留 `layout_engine` 插件位，未来可接自研或
   第三方模型，而不改分块与检索。
4. 标题层级、页眉页脚、去重都属于「规范化」阶段，必须在分块前完成。
5. 任何外部增强都要有开关、置信阈值与回退，不能成为单点。

对应的 IPX 实现与设计见
[Document Intelligence 设计](../architecture/document-intelligence.md)。
