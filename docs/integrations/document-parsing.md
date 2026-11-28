# MinerU / Docling 文档解析

## 用途

原生解析只支持 UTF-8 TXT/Markdown 与可提取文本的 PDF。配置外部解析器后，
扫描件、复杂版面与 Office 文档可以交给 MinerU 或 Docling，平台侧仍然只拿到
纯文本，切片、嵌入与引用链路不变。

> 定位：这是**过渡后端**。IPX 的目标架构是原生的
> [Document Intelligence](../architecture/document-intelligence.md)：外部解析器
> 只负责 OCR/复杂版面，结果最终收敛到 `IPXDocumentIR`，分块与检索不再依赖
> 某个上游的返回格式。

## 代码位置

| 文件 | 作用 |
|---|---|
| `services/api/parsers/base.py` | `DocumentParser` 协议、HTTP 适配器、路由与回退 |
| `services/api/parsers/native.py` | 原有 TXT/PDF 行为与错误文案 |
| `services/api/parsers/mineru.py` | MinerU 适配 |
| `services/api/parsers/docling.py` | Docling 适配（预留 Office 类型） |
| `services/api/ingestion.py` | `extract_payload()` 调用 `parse_document()` |

## 接口约定

外部服务只需要实现：

```text
POST {base_url}/parse
Content-Type: multipart/form-data  字段名: file
Accept: application/json, text/plain
```

响应可以是 JSON（取 `text` / `markdown` / `md_content` / `content` /
`result.text` / `pages[].text`）或纯文本。这样 MinerU、Docling 的原生 API
变化时，只需在它们前面放一层薄适配，平台无需跟随。

## 开关

```bash
IPX_PARSER_MODE=auto|native           # native 强制关闭外部解析
IPX_PARSER_MINERU_URL=http://mineru:8000
IPX_PARSER_DOCLING_URL=http://docling:5001
IPX_PARSER_TIMEOUT=60
IPX_PARSER_FALLBACK=true              # false 时外部失败直接报 422
```

优先级：MinerU → Docling → native。只有 `supports()` 为真的文件才交给外部服务
（当前两者都支持 PDF；Docling 额外声明 docx/xlsx/pptx）。

## 启动

```bash
docker compose -f deployments/compose/compose.yaml --profile core --profile parsing up -d mineru docling
```

这两个镜像体积较大且可能首次启动下载模型，因此不在默认 profile 内。
镜像 tag 与启动参数需按实际版本调整。

## 降级与边界

- 外部解析失败默认回退原生解析并记录警告；`IPX_PARSER_FALLBACK=false` 时返回 422。
- 外部解析出的文本与 pypdf 逐页文本通常不一致，因此该文档不会写入 PDF 页码
  （`pdf_page_spans` 只在完全一致时生效）；平台不虚构页码。
- 上传安全校验（magic number、ClamAV）在解析之前执行，外部解析器不会收到
  已被拒绝的文件。

## 许可

- MinerU：**Apache-2.0 + 附加条款**（不是 AGPL）。在线服务需显著标注使用
  MinerU；MAU 超过 1 亿或月营收超过 2000 万美元需单独商业授权。IPX 当前只做
  HTTP 调用，未复制其代码。
- Docling：MIT；Docling Serve 镜像另见其仓库许可。

## 验证

```bash
pytest -q tests/test_parsers.py tests/test_ingestion_pipeline.py tests/test_file_security.py
pytest -q tests/test_document_intelligence.py   # 原生 IR / 版面 / 表格 / 分块
```
