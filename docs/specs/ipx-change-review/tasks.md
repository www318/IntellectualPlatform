# IPX 变更审阅 · 任务

> 依赖 spec：[spec.md](./spec.md)。按顺序执行，每项完成后验证。

## 1. 后端审阅接口

- [ ] 新建 `services/api/routers/code_review.py`：请求/响应模型、`POST /api/code-reviews`、模型选择 `profile_client` / `get_chat_client`、`complete()` 调用、`_strip_json`、`normalize_review_payload`（路径校验、统计重算、未分组、组数/长度上限）、`record_usage`、`audit`。
- [ ] `services/model_gateway/usage.py`：`PURPOSES` 增加 `"code_review"`。
- [ ] `services/api/routers/__init__.py`：注册 `code_review.router`（`workspace.router` 之后）。
- 验收：无模型 → 503；乱文本 → 502；合法 JSON → 200；响应组统计与输入一致。

## 2. 后端测试

- [ ] 新建 `tests/test_code_review.py`：纯函数 6 类用例（未知路径、重复路径、统计重算、空组、ungrouped、组数上限）；路由 3 类用例（假 `ChatResult` 200、无客户端 503、不可解析 502）。
- 验收：`python -m pytest tests/test_code_review.py -q` 全绿。

## 3. 桌面数据层

- [ ] `desktop/src/types.ts`：`CodeReviewFileInput`、`CodeReviewGroup`、`CodeReviewResult`。
- [ ] `desktop/src/api.ts`：`api.createCodeReview`。
- [ ] 新建 `desktop/src/review.ts`：`diffLines`（LCS，3000 行上限）、`collectReviewFiles`（并发 6、二进制/失败隔离、8000 字符截断）、`requestReview`、`fallbackGroups`。
- 验收：`npm run typecheck` 通过；对当前工作区 `diffLines` 的 `+/-` 与 `git diff --numstat` 一致（抽样 index.html、workspace.ts）。

## 4. 桌面审阅视图

- [ ] 新建 `desktop/src/views/review.ts`：按 spec 4.3 的结构渲染头部、工具栏、错误提示、分组卡片、组说明、文件头、内联 hunks、空态/加载态。
- [ ] `desktop/src/views/workspace.ts`：`editorPanel` 在 review 打开时渲染审阅页；`WorkspaceInput` 增加 review 字段；`gitPanel` 头部增加「AI 审阅」入口。
- [ ] `desktop/src/main.ts`：review 状态、`openReview/refreshReview/closeReview/toggleReviewGroup/toggleReviewFile/toggleReviewed`、`paint()` 映射、事件委托、Esc 优先级、打开/关闭/切分支时重置。
- [ ] `desktop/src/inspector.ts`：「N 个文件已更改」改为 `data-ws-review`。
- [ ] `desktop/src/herdr.css`：新增变更审阅样式区，只用现有变量。
- 验收：`npm run typecheck && npm run build` 通过。

## 5. 真实环境验证

- [ ] 桌面端打开本仓库工作区，点击 AI 面板变更提示，确认 44 个变更被真实分组、总 `+/-` 与 Git 一致。
- [ ] 验证「重新分析」、分组筛选、文件折叠、已读进度、「在编辑器中打开」、关闭返回。
- [ ] 失败演练：停 API 后重试，确认错误文案与本地降级列表，无伪造摘要；恢复 API 后重新分析成功。
- [ ] 截图核对视觉（深色、紧凑、无模板化卡片堆叠），确认无临时文件残留。
