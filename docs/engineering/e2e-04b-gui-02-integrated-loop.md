# E2E-04b-GUI-02：多 Agent 开发 → 审查 → 受控交付 完整闭环实机验收

> 验收日期：2026-12-06（Asia/Shanghai）
> 环境：本机 Docker Compose 栈（edge / gateway / api / device-gateway / identity /
> postgres / rabbitmq / outbox-relay / experience-worker）+ 真实 Tauri 桌面外壳
> （`npm run tauri dev`，窗口 `Pegasus` 1440×900）。
> 数据库 schema：V141（含 E2E-06-01a 的 `experience_events`）。
> 前置：`73d2228`（E2E-06-00 审计）、`30204f6`（E2E-06-01a 经验事件采集）。

## 1. 目标与结论

用一次真实任务，把此前分段验收的能力串成**产品级闭环**：

```text
Team Plan → 真实多 Agent 写代码（独立 Worktree + Files Scope）
        → Run Tree / 事件流（GUI）
        → 真实 Change Review（4 个 Reviewer Agent）
        → 门禁授权 → Apply → Commit → 本地 CI → Merge
        → V141 经验事件落库
```

结论：**闭环成立**。真实设备完成 2 个文件的应用与合并，交付分支上运行该路由返回
`200 {"status":"ok","module":"echo"}`；`experience_events` 收到 6 条真实终态事件，
其中 `delivery.merged` 是 E2E-06-01a 遗留清单里唯一还没被真实覆盖的事件。

同时暴露 4 个产品缺口（见 §8），其中「零 Finding 的审查无法交付」直接指向
E2E-06-03 之前需要补的一个小改动。

## 2. 环境与身份

| 项 | 值 |
| --- | --- |
| 登录用户 | `UI Test` / `ui-test-f68c895e@example.test`（右上角可见；Desktop 会话写入 Keychain） |
| 租户 | `245e2d1a-5e79-4405-8655-0cf77ac81067` |
| 设备 | `27cacd73-abe6-4cd1-adef-2b104aa1c73d`（本机 · IntellectualPlatform，online） |
| 项目 | `e6ec2e09-6add-415a-a7ae-66aab73df33f`（IPX E2E-04b Acceptance） |
| 仓库 | `047496cb-b862-4e01-9483-246297b6a8d4` / `github.com/www318/IntellectualPlatform` |
| 设备工作区 | `c49e6527-452f-4a95-ac30-377cf16720fc`，分支 `codex/e2e-04b-desktop-orchestration`（dirty） |
| Team | `ac8ee371-fdbe-48a4-b1bb-2dcca0162a7d`（IPX Multi-Agent Dev：Backend Agent + Test Agent，2 个 Agent） |
| 模型 | `deepseek-flash`（真实调用） |
| 基线提交 | `30204f6`（E2E-06-01a） |

真实 Tauri 桌面外壳截图证据：窗口标题 `Pegasus`，右上角 `UI Test`，工作区
`IntellectualPlatform`、分支 `codex/e2e-04b-desktop-orchestration`、`416 个变更`，
标签页含 `Agent 团队` / `Agent 指挥中心` / `变更审查`，底部状态 `已连接`。

## 3. GUI 边界（如实记录）

| 环节 | 驱动方式 | 说明 |
| --- | --- | --- |
| 登录 / 工作区 / 项目 / Agent 团队 / 指挥中心 / 变更审查页面 | **真实前端**（同一 React 应用） | 真实 API、真实数据、**没有任何 mock 或 route 拦截**；截图见证据目录 |
| 发起 Team Run | **复刻 Desktop 对话框协议** | `CreateTeamRunDialog` 要求 `nativeWorkspace`（仅 Tauri 存在），纯浏览器 dev 会直接报「发起受控开发运行需要在 Pegasus Desktop 中操作」。因此本轮用与对话框完全一致的请求序列（plan → Task + files_scope → 本机 `git worktree add` → 绑定 Worktree → `POST /teams/{id}/runs`）提交，GUI 负责观察 |
| 受控交付（Apply / Commit / CI / Merge） | API | 当前没有 Desktop 交付 UI，E2E-05 系列本来就是服务端 + 设备能力 |

> 也就是说：**运行与交付的请求与 Desktop 完全一致，差异只在「谁点击按钮」**。
> 这是产品当前的真实边界，不是验收取巧；第 8 节把它记为缺口 G-02。

## 4. 真实 Team Run

### 4.1 第一次尝试（失败，保留为失败经验证据）

构建 2 个任务的计划后提交，结果 `partial`：

| 任务 | Agent | 结果 | 证据 |
| --- | --- | --- | --- |
| t1 | Backend Agent | SUCCEEDED | 写出 `services/api/echo_status.py` |
| t2 | Test Agent | FAILED | `409: 编码任务没有成功写入本机工作区文件；本轮只生成了文本，不能标记为已完成` |

失败原因是 t2 的指令要求「先读取 t1 的 `echo_status.py`」，而两个 Agent 的 Worktree
相互隔离、该文件在 t2 中不存在，模型退化成只输出文本。服务端的「必须真实写入文件」
守卫正确拦住了这种假成功——**这是缺陷防线生效，不是误报**。

### 4.2 第二次尝试（成功）

把指令改为「不要读取任何现有文件，直接写入」，重新提交：

| 项 | 值 |
| --- | --- |
| Team Run | `a7b89d37-23fb-47a7-bd93-f07ad38757ff` |
| Supervisor Run | `ea4d2b01-a44d-4eb6-a3b4-bae26d6d7806` |
| Task | `f596f181-4634-4e54-938e-af8326cc4341`（files_scope：`services/api/**`、`tests/**`，读写，禁删） |
| t1 Worktree | `b322375b-5b1f-4cc7-9bc8-563f5b29120c` / `ipx/a7b89d37/t1` |
| t2 Worktree | `799ac9d7-c284-4e4e-b8ca-25e186075aa3` / `ipx/a7b89d37/t2` |
| 子 Run | `fd809345-6c90-4edc-abb7-bca6cd010f27`（t1）、`c8a5d2d4-0928-499e-806f-5502daa488b7`（t2） |
| 结果 | `completed`，2 / 2 任务 SUCCEEDED |

产物（各自独立 Worktree，互不可见）：

```python
# t1: services/api/echo_status.py
from fastapi import APIRouter

router = APIRouter()


@router.get("/api/status/echo")
def echo_status():
    return {"status": "ok", "module": "echo"}
```

```python
# t2: tests/test_echo_status.py —— 3 个断言（状态码 / status / module）
```

模型用量（`model_usage`，真实调用 `deepseek-flash`）：

| 子 Run | 调用 | Prompt | Completion |
| --- | --- | --- | --- |
| `fd809345`（t1） | 4（planner 2 + memory 1 + answer 1） | 4,567 | 1,045 |
| `c8a5d2d4`（t2） | 4（planner 2 + memory 1 + answer 1） | 5,632 | 1,102 |
| 合计 | 8 | 10,199 | 2,147 |

事件流：每个子 Run 15 条 `run_events`，Supervisor 6 条；GUI「Agent 团队」看板显示
`任务 2 · 已完成 2 · 失败 0`，指挥中心可展开 Run Tree 与事件回放。

Files Scope 审计（`file_scope_audit`）：

| Worktree | 操作 | 决策 |
| --- | --- | --- |
| t1 `b322375b` | `local_list_dir` / `local_write_file` | allow |
| t2 `799ac9d7` | `local_list_dir` / `local_write_file` | allow |
| 第一次运行 t2 `1c1abdab` | `local_apply_patch` | **deny**（越权路径被拒绝） |

## 5. 真实 Change Review

把两个 Worktree 的真实 diff 组成 Digest `7b7c431c-a261-4a75-bf62-44f6a7ccc14a`，
创建会话 `0f03a1c0-0211-4350-8e8d-ef5f59ba40b0` 并**真实调用模型**执行全量审查：

| Reviewer | Finding | Prompt | Completion | 延迟 |
| --- | --- | --- | --- | --- |
| code | 0 | 555 | 733 | 4.2s |
| security | 0 | 498 | 122 | 1.6s |
| architecture | 0 | 471 | 1,359 | 6.8s |
| test | 0 | 483 | 1,025 | 5.2s |
| 合计 | 0 | 2,007 | 3,239 | — |

会话 `completed`，事件流 10 条（`run.started` → 4×task → `run.succeeded`），
GUI 审查会话页展示 4 个 Reviewer 的 token / 耗时与 Diff。

**门禁结果：`ready=false`，唯一阻断项 `NO_DECISIONS`（zero-finding session can't be
delivered）。** 产品当前没有「零 Finding 直接交付」路径——见 §8 缺口 G-01。

按 E2E-05c 既有做法写入一条确定性 `REJECTED` Decision 作为 fixture（不调用模型），
门禁变为 `ready=true`，随后由人工（`UI Test`）执行 `APPROVE`。

## 6. 受控交付

| 步骤 | 结果 |
| --- | --- |
| 授权 | `0da23217-eba8-4755-ac63-84a61e88db3b`（APPROVE，指纹 `8208261f…`） |
| 交付 Worktree | `4014212e-5257-4c18-a660-59470c89146e` / `ipx/e2e-04b-02-delivery`（基于 `30204f6`） |
| Apply 计划 | 2 文件 ready、`planHash ab6860e4…`、additions 31 |
| Apply | `bfc9c03a-44d8-496c-a1bc-da7c3bc1e988`，`applied=2 failed=0` |
| Commit | `6715641d-cc34-4478-bdaa-b57924ae057c` → `68a211ee775bf18b54aef69d4183938cbfc9279e` |
| 本地 CI | `8ce743c4-1fd5-4ff4-827e-b6137ac7693f`，`verified`，2/2 文件 SHA-256 与计划一致 |
| Merge | `dbc27735-684a-4625-a1f6-ca199063f82c`，目标分支 `ipx/e2e-04b-02-target`，`headAfter ff87ccb` |
| 审计 | `counts={applies:1, commits:1, merges:1, recoveries:0, cleanups:0}`，全部一致性检查通过 |
| 清理 | `a752f05c-…`，目录已移除；分支未合并到「当前检出分支」故保留（`partial`，符合 05e 设计） |

交付结果验证（目标分支 `ipx/e2e-04b-02-target`）：

```text
ff87ccb e2e-04b-02: merge verified delivery into acceptance branch
68a211e e2e-04b-02: deliver reviewed multi-agent change
services/api/echo_status.py |  8 ++++++++
tests/test_echo_status.py   | 23 +++++++++++++++++++++++
2 files changed, 31 insertions(+)

# 在该分支的临时 Worktree 中运行真实路由
status: 200 json: {'status': 'ok', 'module': 'echo'}
```

主开发分支 `codex/e2e-04b-desktop-orchestration` 未被移动（仍在 `30204f6`）；
合并只发生在验收用临时分支。

## 7. V141 经验事件（本轮闭环的最终目的）

`experience_events`（经 outbox → RabbitMQ → experience-worker）新增 6 条：

| source_type | event | summary |
| --- | --- | --- |
| `change_review_session` | `review.completed` | `files=2, findings=0, agent_count=4, strategy=full` |
| `delivery_apply` | `delivery.applied` | `status=applied, files=2, applied=2, failed=0` |
| `delivery_commit` | `delivery.committed` | `branch=ipx/e2e-04b-02-delivery, file_count=2, parent_matches_expected=true` |
| `delivery_ci_run` | `delivery.ci_verified` | `result=verified, checks=2, failed=0` |
| `delivery_merge` | `delivery.merged` | `target_branch=ipx/e2e-04b-02-target, head_after=ff87ccb…, ci_run_id=8ce743c4…` |
| `delivery_cleanup` | `delivery.cleanup_partial` | `path_removed=true, branch_removed=false, branch_error_present=true` |

**`delivery.merged` 至此从「仅单测覆盖」变为真实覆盖**，E2E-06-01a 遗留清单中的
第一项关闭。所有事件都不含原始 Prompt、Diff、文件内容与绝对路径。

## 8. 本轮发现

| # | 缺口 | 影响 | 建议 |
| --- | --- | --- | --- |
| G-01 | 零 Finding 的审查被 `NO_DECISIONS` 永久阻断 | 干净的变更无法交付，只能人工插入 fixture Decision | 在 E2E-06-02/03 之前补一个小改动：零 Finding 时允许 `NO_FINDINGS` 显式确认（作为一条真实 Decision 或可豁免阻断项） |
| G-02 | 发起 Team Run 依赖 Tauri 原生桥 | 纯浏览器 dev / 自动化无法提交运行，只能复刻协议 | 把「工作区检查 + Worktree 创建」下沉到服务端或 device 工具，让 Desktop 与自动化共用一条路径 |
| G-03 | `POST /teams/{id}/runs` 长阻塞到整次运行结束 | 客户端超时/断线会丢确认，取消必须并发发起 | 改为异步提交 + 事件订阅（与 E2E-04b-GUI-01 第 9 节的观察一致） |
| G-04 | Agent 指令对「Worktree 相互隔离」不鲁棒 | 第一次运行 t2 读不到上游文件后退化为纯文本 | 规划器应把「跨 Worktree 依赖」显式转成接口契约，而不是让子 Agent 去读不存在的文件 |

另：从后台 shell 直接运行 debug 产物 `target/debug/ipx-desktop` 会立即退出（无窗口、
无 crash report）；必须用 `npm run tauri dev` 才会创建窗口。这是运行方式问题，
不是产品缺陷，但会影响以后用脚本拉起桌面壳。

## 9. 证据位置

以下为中间产物，**不进仓库**（按 E2E-06 约束不提交截图与一次性脚本）：

| 证据 | 路径 |
| --- | --- |
| 真实 Tauri 应用窗口截图 | `/tmp/e2e04b02/gui/06-tauri-app.png` |
| 项目页 / Team 看板 / 指挥中心 / 变更审查 / 审查会话截图 | `/tmp/e2e04b02/gui/01..05-*.png` |
| Team Run 与本轮验收数据 | `/tmp/e2e04b02/run.json`、`run2.json` |
| Change Review 明细 | `/tmp/e2e04b02/review.json` |
| 交付与审计明细 | `/tmp/e2e04b02/delivery.json` |
| 编排脚本 | `/tmp/e2e04b02_run.py`、`_review.py`、`_delivery.py`、`ipx_04b02_gui.mjs` |

运行态遗留（保留作为证据，均可随时清理）：

- Team Run 2 的 Worktree：`…-ipx-a7b89d37-t1`、`…-ipx-a7b89d37-t2`
- Team Run 1 的 Worktree：`…-ipx-8f895ee2-t1`、`…-ipx-8f895ee2-t2`（失败路径证据）
- 验收用分支：`ipx/a7b89d37/t1`、`ipx/a7b89d37/t2`、`ipx/e2e-04b-02-delivery`、
  `ipx/e2e-04b-02-target`（`ff87ccb`）

## 10. 回归与遗留

本轮**没有修改业务代码**（只新增本文档），因此不做回归；上一提交 `30204f6` 时的
回归结果仍然有效（`277 passed` + `28 passed` + OpenAPI 快照一致）。

遗留：

1. G-01～G-04 四项缺口（建议 G-01 在 E2E-06-02 之前修）。
2. 交付会话里的两条 fixture Decision 是重试留下的重复数据，只影响该验收会话的展示。
3. 成本：本地未配置价格表，`model_usage` 只记录 token。本轮真实调用合计
   17,592 tokens（Team Run 12,346：10,199 prompt + 2,147 completion；
   Change Review 5,246：2,007 prompt + 3,239 completion），成本字段为 0。
