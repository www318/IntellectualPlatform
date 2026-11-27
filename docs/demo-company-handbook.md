# IPX 产品与部署手册

Intellectual Platform（IPX）是企业知识与智能体平台。当前演示版支持创建知识库、上传 PDF/TXT/Markdown 文档，并根据文档内容检索答案和展示来源片段。

## 本地启动

使用 Python 3.11 或更新版本，执行 `pip install -r requirements.txt`，然后运行 `make run`。浏览器访问 `http://localhost:8000`。API 说明可在 `/docs` 查看。

## 当前检索边界

当前版本使用本地词项匹配，不调用云端模型，也不上传数据到外部服务。回答会返回命中的原文片段作为引用。扫描 PDF、图片 OCR、Office 文件解析和向量语义检索暂未包含在演示版中。
