# IPX 变更审阅（AI Code Review）· 技术设计

> 状态：待确认后实施
> 范围：本机工作区未提交变更的 AI 语义分组审阅页（后端 1 个接口 + 桌面主区域）
> 参照：Herdr 变更审阅页（分支头、总增减、分组卡片、组说明、多文件内联 Diff、审阅进度、Re-analyze）

## 1. 目标与边界

### 1.1 目标

1. 从真实 `git status` / `git diff` 收集当前工作区的全部未提交变更。
2. 调用平台已配置的模型（DeepSeek，见根目录 `.env`）把文件按“变更意图”分组，生成组标题与说明。
3. 在桌面主区域渲染完整审阅页：分支头、真实 `+A/-D` 总数、AI 分组卡片、组说明、按文件内联统一 Diff、已读进度、重新分析。
4. 模型不可用时显示明确错误，并降级为本地单一分组；**不伪造任何 AI 摘要**。

### 1.2 不做

- 不做「origin/multi-repo」这类远端基线对比：现有数据源只有 `HEAD ↔ 工作区`，页面必须如实标注。
- 不做行内评论、审阅结果持久化、多人协作审阅。
- 不改造 Monaco、不改现有单文件 Diff / Git 面板行为。

## 2. 现状事实（实现依据）

| 事实 | 位置 |
| --- | --- |
| 工作台渲染入口 | `desktop/src/views/workspace.ts:497 renderWorkspace` |
| Git 侧栏与编辑器区 | `desktop/src/views/workspace.ts:222 gitPanel`、`:295 editorPanel` |
| Git 状态与单文件 Diff 来源 | `desktop/src/workspace.ts`：`workspaceApi.gitStatus/gitDiff` |
| Tauri Diff 实现（original/modified/binary） | `desktop/src-tauri/src/workspace.rs:602 git_diff`、命令 `:1420` |
| 桌面主状态 | `desktop/src/main.ts:341 state.workspace`；渲染映射 `:810`；重置 `:4686` |
| 单文件 Diff 打开 | `desktop/src/main.ts:5169 openGitDiff` |
| AI 面板「N 个文件已更改」 | `desktop/src/inspector.ts:304`（当前 `data-ws-show-git`） |
| 事件委托 | `desktop/src/main.ts:7007` 起 |
| API 路由注册 | `services/api/routers/__init__.py:27 ROUTERS` |
| 鉴权 / 审计 / DB | `Depends(current_user)`、`common.audit`、`Depends(get_db)` |
| 模型调用 | `services/model_gateway/client.py`：`get_chat_client()` / `profile_client()` / `ChatResult` |
| 用量记账 | `services/model_gateway/usage.py:21 record_usage`（`PURPOSES:18`） |
| 现有模型配置 | 根 `.env`：`IPX_LLM_PROVIDER=deepseek`、`IPX_CHAT_MODEL` 已配置 |

**审阅范围定义**：`branch` 的未提交变更（`HEAD ↔ 工作区`）。页面头部显示 `<branch> · 工作区 vs HEAD`，不展示远端基线。

## 3. 后端接口

### 3.1 新文件 `services/api/routers/code_review.py`

```python
router = APIRouter()

class ReviewFile(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    status: str = Field(default="modified", max_length=24)
    additions: int = Field(default=0, ge=0, le=1_000_000)
    deletions: int = Field(default=0, ge=0, le=1_000_000)
    diff: str = Field(default="", max_length=8000)   # 统一 Diff 片段，超出由桌面截断

class CodeReviewRequest(BaseModel):
    branch: str = Field(default="", max_length=200)
    base: str = Field(default="HEAD", max_length=200)
    model_profile_id: str = Field(default="", max_length=64)
    files: list[ReviewFile] = Field(min_length=1, max_length=1000)

@router.post("/api/code-reviews")
def create_code_review(body, auth=Depends(current_user), db=Depends(get_db)): ...
```

响应：

```json
{
  "id": "uuid",
  "created_at": "2026-12-01T09:00:00Z",
  "model": "deepseek-chat",
  "latency_ms": 1234,
  "totals": {"files": 44, "additions": 1320, "deletions": 51},
  "groups": [
    {"id": "g1", "title": "…", "summary": "…", "files": ["a.py"], "additions": 107, "deletions": 18}
  ],
  "ungrouped": ["b.ts"]
}
```

### 3.2 处理流程

1. `files` 去重（按 path），丢弃 `diff` 中非 UTF-8 替换符过多的项；总 diff 字符数上限 45000，按文件改动量从大到小分配（每文件最多 8000 字符），其余文件只保留路径与行数，避免超出模型上下文。
2. 选择客户端：`profile_client(db, tenant, model_profile_id)`（若传入）否则 `get_chat_client()`；为 `None` 时 `HTTPException(503, "尚未配置可用的模型…")`。
3. 调 `client.complete(messages, temperature=0.1, max_tokens=12000)`（deepseek-flash 的 reasoning tokens 会占用输出预算；超时沿用 `IPX_CHAT_TIMEOUT`）。
4. `_strip_json` 解析（复用与 `planner.py` 相同的容错思路：去 fence、取首尾花括号）。
5. `normalize_review_payload(payload, files, max_groups=8)` **纯函数**：
   - 只保留输入中存在的 path；每个文件最多归入一个组；
   - 组标题 `<=80` 字、说明 `<=600` 字，去空组；
   - **增减行数一律由服务端按输入文件重算**，不采信模型数字；
   - 未被分组的文件进入 `ungrouped`；
   - 可用组为 0 时抛 `HTTPException(502, "模型未能返回可用的变更分组")`。
6. `record_usage(db, tenant, "code_review", model=..., tokens..., latency_ms=..., status="ok"|"error")`；把 `"code_review"` 加入 `usage.PURPOSES`。
7. `audit(db, auth, "code_review.analyze", "code_review", id, {"files": n, "groups": n, "model": ...})` 后 `db.commit()`。
8. 错误语义：模型超时/失败 → `503`（detail 含原因摘要）；解析失败 → `502`；参数非法 → `422`。**任何失败都不返回 200 降级结果。**

### 3.3 Prompt

System：

```
你是资深代码审阅助手。用户会给出一个分支里未提交的变更文件列表（含增减行数与统一 Diff）。
请按“变更意图”把文件分组，例如：命令行参数、配置与服务端、分析流程、测试与文档。
规则：
1. 只使用列表中出现的文件路径，不要发明路径；每个文件只归入一组。
2. 组的 title 不超过 20 字，summary 用 2-4 句说明“改了什么、为什么、有什么风险”，不要复述文件名。
3. 组数不超过 {max_groups}；确实无法归类时留下未分组，不要硬凑。
4. 只输出 JSON，不要 Markdown 代码块或解释。
输出格式：{"groups":[{"title":"…","summary":"…","files":["path"]}]}
```

User：分支名、基线 `HEAD`、逐文件 `path / status / +A -D / diff`。

### 3.4 注册与测试

- `services/api/routers/__init__.py`：import `code_review`，在 `ROUTERS` 中 `workspace.router` 之后加入 `code_review.router`。
- `tests/test_code_review.py`：
  - 纯函数：未知路径被丢弃、重复文件只保留一次、组统计重算、空组过滤、`ungrouped` 正确、组数上限。
  - 路由：monkeypatch `code_review.get_chat_client` 返回假客户端 `ChatResult(text=合法 JSON)` → 200 且结构正确；无客户端 → 503；返回乱文本 → 502。沿用 `conftest.register_account` + `TestClient(app)`。

## 4. 桌面端

### 4.1 类型与 API 封装

- `desktop/src/types.ts` 新增：`CodeReviewFileInput`、`CodeReviewGroup`、`CodeReviewResult`（字段与 3.1 响应一致）。
- `desktop/src/api.ts` 的 `api` 对象新增：

```ts
createCodeReview(input: {
  branch: string; base: string; model_profile_id?: string;
  files: CodeReviewFileInput[];
}) { return request<CodeReviewResult>("/code-reviews", { method: "POST", body: input }); }
```

模型选择复用 `state.chat.modelProfileId`（与 AI 对话一致）。

### 4.2 新文件 `desktop/src/review.ts`（纯逻辑）

- `diffLines(original, modified, context = 3)`：
  - 行级 LCS/Myers 实现（无新依赖）；单侧行数 > 3000 时返回 `truncated: true` 与空 hunks；
  - 返回 `{ hunks: [{header, rows: [{kind: "ctx"|"add"|"del", oldNo, newNo, text}]}], additions, deletions, truncated }`；
  - 统计来自真实 Diff 结果，供页面与后端请求使用。
- `collectReviewFiles(status: GitStatus)`：并发上限 6 调 `workspaceApi.gitDiff`；二进制记 `binary: true`（不渲染 hunk，仅文件头）；失败文件记录到 `errors[]`，不阻断整体；后端 payload 的 `diff` 取前 8000 字符。
- `requestReview(payload)`：调 `api.createCodeReview`。
- `fallbackGroups(files)`：仅返回一个 `{title: "全部变更", summary: ""}` 组，用于模型失败时的**诚实降级**。

### 4.3 新文件 `desktop/src/views/review.ts`（渲染）

`renderReviewPanel(input: ReviewInput): string`，结构（沿用 IPX 安静、精确的深色设计，全部使用现有 CSS 变量）：

```
.ws-review-page
  .ws-review-head           分支图标 + "<branch> · 工作区 vs HEAD" + "N 个未提交文件"
  .ws-review-toolbar        "全部变更" 胶囊 | +A −D | 已读 x/y | [重新分析] [源代码管理] [关闭]
  .ws-review-notice         仅失败时：AI 分组失败原因 + [重试]；标注“以下为本地文件列表，未生成 AI 摘要”
  .ws-review-groups         横向滚动卡片；每卡：图标 + 标题 + +A −D + N files；点击筛选/取消筛选
  .ws-review-detail         当前组标题 + summary（无 summary 时不显示段落）
  .ws-review-file           文件头：路径、状态 chip、+A −D、[已读] [在编辑器中打开] [折叠]
  .ws-review-hunks          统一 Diff：@@ 头 + 双行号槽 + +/- 标记 + 代码行
  .ws-review-empty          工作区干净 / 无文件
```

交互（全部真实）：

- 分组卡片：点击进入该组，再点或点「全部变更」回到全部。
- 文件折叠：按文件记忆展开状态；「已读」切换并实时更新 `x/y` 进度（会话内存储）。
- 「在编辑器中打开」：关闭审阅并调用现有 `openGitDiff(path)`（单文件 Monaco Diff）。
- 「重新分析」：重新读取 `git status` 与所有 Diff，再请求模型；分析中禁用按钮并显示阶段文案。
- 「关闭」：返回原编辑器/文件视图。
- 加载态：`正在读取变更 i/n…`（真实进度）→ `正在分析变更…`。
- 失败态：显示后端 `detail`；仍可浏览本地文件与内联 Diff（来自 `fallbackGroups`），但组说明为空。

### 4.4 `desktop/src/main.ts` 状态与行为

`state.workspace.review` 新增：

```ts
{
  open: boolean, loading: boolean, loadingDone: number, loadingTotal: number,
  analyzing: boolean, error: string | null, fallback: boolean,
  result: CodeReviewResult | null, files: ReviewRenderFile[],   // 含 original/modified/hunks
  activeGroup: string | null, reviewed: Set<string>, collapsed: Set<string>,
  token: number
}
```

新增函数（放在 `openGitDiff` 附近）：

- `openReview()`：若有未保存修改先提示保存；暂停浏览器预览；按 `collectReviewFiles` → `requestReview` 顺序执行；token 校验防止旧请求回写。
- `refreshReview(keepReviewed = false)`：重新收集并分析；重新分析保留已读集合（按 path）。
- `closeReview()`、`toggleReviewGroup(id)`、`toggleReviewFile(path)`、`toggleReviewed(path)`。
- 重置：`closeWorkspace` / 打开新目录 / 切换分支时清空 review 状态（`:4686` 附近）。
- 渲染映射（`:810`）：把 review 状态传给 `renderWorkspace`；`editorPanel` 在 `review.open` 时返回 `renderReviewPanel(...)`，优先级低于 `stashView`、高于普通文件编辑；终端仍可同时显示。
- 事件委托（`:7007` 附近）新增 `data-ws-review`、`data-ws-review-close`、`data-ws-review-retry`、`data-ws-review-refresh`、`data-ws-review-group`、`data-ws-review-file`、`data-ws-review-done`、`data-ws-review-open-file`。
- Esc：审阅打开时优先关闭审阅（在现有 Diff/stash 的 Esc 处理之前）。

### 4.5 入口

1. `desktop/src/inspector.ts:304` 的「N 个文件已更改」按钮：`data-ws-show-git` → `data-ws-review`，副文案改为「打开 AI 变更审阅」；上下文面板里指向源代码管理的入口保留。
2. `desktop/src/views/workspace.ts:222 gitPanel` 头部新增「AI 审阅」按钮（`data-ws-review`），位于分支/计数旁。

### 4.6 样式

`desktop/src/herdr.css` 末尾新增 `/* ---- 变更审阅 ---- */` 区块，覆盖 4.3 的全部类名；只使用现有颜色变量与 `--radius`、间距体系；Diff 行使用低饱和的增/删底色，不引入语法高亮，保持安静。窄屏（< 900px）下分组卡片换行、行号槽收窄。

## 5. 验证

1. `python -m pytest tests/test_code_review.py tests/test_chat_model_selection.py -q`
2. `cd desktop && npm run typecheck && npm run build`
3. 真实工作区（本仓库，44 个变更）：打开桌面端 → 点击 AI 面板「44 个文件已更改」→ 看到真实分组、总增减、每个文件内联 Diff；「重新分析」结果变化；标记已读后进度递增；点「在编辑器中打开」进入单文件 Monaco Diff。
4. 失败演练：停掉 API（或临时清空模型配置）→ 页面显示明确错误与 `全部变更` 本地降级列表，无任何伪造摘要。
5. 检查无临时预览文件残留。

## 6. 关键决策

| 决策 | 理由 |
| --- | --- |
| 审阅范围 = 工作区 vs HEAD | 现有数据源只有未提交变更；远端基线需要新的 Tauri/Git 命令，不在本次范围 |
| 分组/摘要只来自模型，失败即报错 + 本地降级 | 满足“真实数据、禁止假交互”，降级内容可一眼识别 |
| 统计由桌面 Diff 计算、后端重算 | 不信任模型数字，保证 `+A/-D` 与 Diff 一致 |
| 自研行级 Diff 渲染，不用多实例 Monaco | 57 文件多实例过重；自研可精确控制行号与折叠，且无新依赖 |
| 不持久化审阅结果 | 与现有 Git 面板一致，以磁盘 Diff 为唯一事实源 |
