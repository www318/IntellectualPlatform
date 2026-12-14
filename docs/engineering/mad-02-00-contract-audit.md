# MAD-02-00 · 全量 API 契约审计（只读）

> 审计基准：`main` @ `221a47d`（MAD-01 已合入），OpenAPI 快照 `contracts/openapi/ipx-api-v1.json`（380 paths / 463 operations）。
> **本次为只读审计，未修改任何代码。**
> 审计方法：解析 OpenAPI 快照 + 扫描 `services/api/routers/*.py` 源码 + 扫描 `desktop/src`、`web/src`、`mobile` 的调用点。

## 1. 结论

MAD-01 建立的生成链路可复用，但**剩余工作量比预期大，且存在两个 MAD-01 未暴露的契约问题**：

| 发现 | 影响 |
| --- | --- |
| **398 / 463 个操作的 2xx 响应 schema 为空** | 需逐模块补响应模型；不能批量生成 |
| **Change Review 是唯一的 camelCase 模块，其余全部 snake_case**（2 个混合） | MAD-01 的 camelCase 类型是例外而非惯例；MAD-02 必须按 snake_case 建模 |
| **5 条 SSE 路径中 3 条未声明事件契约** | 不能按普通 JSON 响应建模，必须单独定义事件类型 |
| **152 个 Pydantic 模型全部是请求模型，0 个 `response_model`** | 响应侧没有任何类型约束，需从源码逐字段确认 |
| **响应来源有三种形态** | 建模时必须先确认该模块属于哪一种，不能套用统一模板 |

## 2. 全局统计

| 指标 | 数值 |
| --- | --- |
| 路径数 | 380 |
| 操作数 | 463 |
| 2xx 响应 schema 为空（EMPTY） | **398** |
| 2xx 响应 schema 已声明（TYPED） | 41（全部来自 MAD-01 的 Change Review） |
| SSE 已声明 | 2（Change Review） |
| 204 No Content（无需模型） | 22 |
| `components.schemas` 总数 | 239 |
| 被 `requestBody` 引用 | 142 |
| 被 2xx 响应引用 | 38 |
| router 内声明的 Pydantic 模型 | 152（分布在 17 个 router） |
| `response_model` 声明 | **0** |
| 前端引用到的路径 | 209 / 380 |
| EMPTY 操作中有前端引用 | **232 / 398** |

## 3. 模块清单（按前端引用排序）

`EMPTY` = 需补响应模型的操作数；`前端引用` = 三端源码中匹配到该模块路径的字面量次数。

| 模块 | 操作 | EMPTY | 前端引用 | 建议批次 |
| --- | --- | --- | --- | --- |
| plugins | 19 | 18 | 38 | **MAD-02-01** |
| auth | 10 | 9 | 28 | **MAD-02-01** |
| agent | 20 | 20 | 24 | MAD-02-02 |
| skills | 12 | 11 | 23 | **MAD-02-01** |
| agents | 15 | 15 | 22 | MAD-02-02 |
| devices | 12 | 12 | 17 | **MAD-02-01** |
| knowledge-bases | 10 | 9 | 17 | MAD-02-03 |
| collaborations | 8 | 8 | 16 | MAD-02-04 |
| knowledge-graph | 45 | 45 | 15 | MAD-02-05（最大） |
| documents | 18 | 16 | 15 | MAD-02-03 |
| tool-approvals | 4 | 4 | 14 | **MAD-02-01** |
| workflows | 11 | 11 | 13 | MAD-02-04 |
| feishu | 6 | 4 | 12 | MAD-02-06 |
| context | 19 | 19 | 11 | MAD-02-05 |
| data-sources | 10 | 9 | 11 | MAD-02-03 |
| autonomy | 7 | 6 | 11 | MAD-02-06 |
| mcp | 10 | 10 | 10 | MAD-02-06（含 SSE） |
| artifacts | 5 | 5 | 9 | MAD-02-03 |
| learning | 5 | 5 | 9 | MAD-02-06 |
| model-profiles | 4 | 3 | 9 | MAD-02-04 |
| guidance | 9 | 9 | 8 | MAD-02-06 |
| oauth | 6 | 5 | 8 | MAD-02-06 |
| model-providers | 5 | 4 | 8 | MAD-02-04 |
| runs | 9 | 9 | 7 | MAD-02-02（含 SSE） |
| harnesses | 4 | 4 | 7 | MAD-02-04 |
| memories | 8 | 7 | 6 | MAD-02-05 |
| projects | 6 | 5 | 6 | MAD-02-04 |
| templates | 3 | 2 | 6 | MAD-02-06 |
| task-control | 10 | 10 | 5 | MAD-02-02 |
| workspaces | 10 | 9 | 5 | MAD-02-04 |
| tasks | 8 | 6 | 5 | MAD-02-04 |
| teams | 4 | 3 | 4 | MAD-02-02 |
| organizations | 2 | 2 | 4 | MAD-02-06 |
| users | 1 | 1 | 4 | MAD-02-06 |
| budgets | 3 | 3 | 3 | MAD-02-06 |
| tools | 2 | 2 | 3 | MAD-02-06 |
| departments | 1 | 1 | 3 | MAD-02-06 |
| plugin-marketplace | 8 | 8 | 2 | MAD-02-07 |
| team-runs | 3 | 3 | 2 | MAD-02-02 |
| evaluations | 2 | 2 | 2 | MAD-02-07 |
| model-prices | 2 | 2 | 2 | MAD-02-07 |
| phone | 2 | 2 | 2 | MAD-02-07 |
| inbox | 1 | 1 | 2 | MAD-02-07 |
| push | 2 | 1 | 2 | MAD-02-07 |
| capabilities | 2 | 2 | 1 | MAD-02-07 |
| health | 2 | 2 | 1 | MAD-02-07 |
| traces | 2 | 2 | 1 | MAD-02-07 |
| change-set-files | 1 | 1 | 1 | MAD-02-07 |
| chat | 1 | 1 | 1 | MAD-02-07 |
| intelligence | 1 | 1 | 1 | MAD-02-07 |

**无前端引用的模块（可能由 CLI / 外部系统 / 服务间调用使用，需单独确认）**

| 模块 | 操作 | EMPTY | 说明 |
| --- | --- | --- | --- |
| a2a | 23 | 23 | Agent-to-Agent 协议，前端未调用 |
| layout-gallery | 7 | 6 | 布局画廊 |
| costs | 5 | 5 | 成本查询 |
| harness | 5 | 5 | Harness 内核 |
| internal | 3 | 3 | 服务间内部接口 |
| audit-logs / code-reviews / model-usage / tool-executions / tool-registry / metrics / (root) | 各 1 | 各 1 | 单操作模块 |

## 4. SSE 端点（必须单独治理）

SSE 在 OpenAPI 中默认显示为 `200 application/json` + 空 schema，**不能按普通 JSON 响应建模**。

| 路径 | 声明位置 | 当前状态 |
| --- | --- | --- |
| `GET /api/change-reviews/sessions/{session_id}/events` | `change_review_sessions.py` | **已声明**（MAD-01，`SessionEventFrame`） |
| `GET /api/change-reviews/digests/{digest_id}/events` | `change_reviews.py` | **已声明**（MAD-01，`oneOf[ReviewRecord, DigestEventFrame]`） |
| `GET /api/runs/{run_id}/events` | `runs.py` | **未声明** |
| `POST /api/agent/chat/stream` | `agent_stream.py` | **未声明** |
| `POST /api/mcp` | `mcp.py` | **未声明** |

**`GET /api/runs/{run_id}/events` 是最关键的一条**：它已有成熟的 `Last-Event-ID` 断点续传、`TERMINAL` 收敛、`HEARTBEAT_SECONDS = 15` 语义，且 `contracts/json-schema/execution-run-event.v1.schema.json` 已定义 43 个 `execution.*` 事件类型与 `payload` 字段集（含 `requires_observation` / `reason` / `attempt` / `next_attempt`）。**建议直接复用该 JSON Schema 生成事件联合类型，不要另建一套。**

`POST /api/mcp` 是 JSON-RPC over SSE，语义与普通事件流不同，需单独判断。

## 5. 命名风格问题（MAD-01 未暴露）

对每个 router 的响应 dict 字面量做 camelCase / snake_case 统计：

| 风格 | router |
| --- | --- |
| **camelCase** | `change_review_sessions.py`(137/27)、`change_reviews.py`(34/12) — **仅 Change Review** |
| **snake_case** | 其余 40+ 个 router（`agent.py` 317/32、`guidance.py` 53/0、`task_control.py` 51/0、`costs.py` 38/0、`runs.py` 36/0、`plugins.py` 33/0、`knowledge.py` 25/0、`autonomy.py` 24/0、`skills.py` 23/0、`tasks.py` 22/0 …） |
| **混合** | `mcp.py`(12/19)、`layout_gallery.py`(6/10) |

**结论：IPX API 的既有惯例是 snake_case，Change Review 是唯一例外。**

对 MAD-02 的影响：
- 按 snake_case 建模，生成的类型会与现有前端手写类型一致，迁移成本低
- 不要把 Change Review 的 camelCase 风格推广到其他模块
- `mcp.py` 与 `layout_gallery.py` 的混合命名需逐字段确认，不能假设统一风格

## 6. 响应来源的三种形态

建模前必须先确认模块属于哪一种：

| 形态 | 特征 | 示例 | 建模方式 |
| --- | --- | --- | --- |
| **A. router 内视图函数** | `def _view/_public/_describe/_row(...)` 返回 dict | `skills.py::_view`、`devices.py::_describe`、`task_control.py::_task_view`、`runs.py::_run_view` | 逐字段镜像该函数 |
| **B. 服务层视图函数** | router 直接 `return service.xxx(...)` | `artifacts.py` → `store.view()`（snake_case）、`workspace.py`、`oauth.py`、`memory.py` | 镜像服务层函数 |
| **C. 直接返回 DB 行** | `dict(row)` / SQL 聚合 | `auth.py`(3)、`knowledge.py`(7)、`agent.py`(6)、`change_reviews.py`(9)、`team.py`(4)、`workflow.py`(3)、`feishu.py`(2) | 字段随 SQL 变，需谨慎；聚合列名不稳定时不要建模为固定结构 |

**风险提示：** 形态 C 的响应字段由 SQL SELECT 列表决定，改 SQL 会静默改变响应结构。这类端点建模后必须加契约测试，否则模型会与实现漂移而不被发现。

## 7. MAD-02 分批建议

按「前端引用高 + 规模适中 + 形态清晰」排序：

| 批次 | 模块 | EMPTY | 选择理由 |
| --- | --- | --- | --- |
| **MAD-02-01** | plugins(18)、auth(9)、skills(11)、devices(12)、tool-approvals(4) | 54 | 前端引用最高（38/28/23/17/14）；`skills.py::_view`、`devices.py::_describe` 为形态 A，边界清晰；`auth` 是所有请求的前置，收益广 |
| **MAD-02-02** | agent(20)、agents(15)、runs(9)、task-control(10)、teams(3)、team-runs(3) | 60 | 执行链路核心；含 `GET /api/runs/{id}/events` SSE，需先定事件契约 |
| **MAD-02-03** | knowledge-bases(9)、documents(16)、data-sources(9)、artifacts(5) | 39 | 知识库链路；`artifacts` 是形态 B（`store.view()` snake_case） |
| **MAD-02-04** | collaborations(8)、workflows(11)、harnesses(4)、model-profiles(3)、model-providers(4)、projects(5)、workspaces(9)、tasks(6) | 50 | 配置与编排 |
| **MAD-02-05** | knowledge-graph(45)、context(19)、memories(7) | 71 | **规模最大**，建议单独排期；`knowledge_graph.py` 无视图函数（形态 C 为主），风险最高 |
| **MAD-02-06** | feishu(4)、autonomy(6)、mcp(10)、learning(5)、guidance(9)、oauth(5)、templates(2)、organizations(2)、users(1)、budgets(3)、tools(2)、departments(1) | 50 | 集成与治理；`mcp` 含 SSE |
| **MAD-02-07** | plugin-marketplace(8)、evaluations(2)、model-prices(2)、phone(2)、inbox(1)、push(1)、capabilities(2)、health(2)、traces(2)、change-set-files(1)、chat(1)、intelligence(1) | 25 | 长尾 |
| **待确认** | a2a(23)、layout-gallery(6)、costs(5)、harness(5)、internal(3) 及 7 个单操作模块 | 52 | 无前端引用，需先确认调用方（CLI / 外部系统 / 服务间）再决定是否建模 |

**每批必须遵守（沿用 MAD-01 已验证的做法）：**
1. 用 `responses={...}` 声明，不用 `response_model=`（后者会过滤字段，改变既有 API 行为）
2. 响应字段后端一定下发 → 不加 `default_factory`；可空但一定下发 → `X | None` 而非 `= None`
3. 逐字段核对源码，不凭前端类型反推
4. 每批独立导出快照、独立测试、独立提交
5. 不触碰并行工作流的 `shell/*`、`tokens.css` 等文件

## 8. 债务清单

| 编号 | 债务 | 来源 | 建议处理 |
| --- | --- | --- | --- |
| **D-01** | `ReviewerExecution` 被两种响应形状共用：`decision_detail` 的 reviewer 带 `contextFingerprint` + `createdAt`，`human_review.service.detail` 的 reviewer 不带。当前用 optional 覆盖两者 | MAD-01 | 拆成 `DecisionReviewerExecution` 与 `AssignmentReviewerExecution` 两个模型；属 Change Review 契约变更，需单独提交（不与 MAD-02 混） |
| **D-02** | `docs/engineering/multi-agent-dev-audit.md` 尚未纳入 Git | 上一轮交付 | 单独提交；本次 MAD-02-00 审计报告同样待提交 |
| **D-03** | `contracts/*.response.json` 样本文件的生成脚本 `tests/test_dump_change_review_contracts.py` 不存在，但 `change-reviews-contract.test.ts` 依赖它 | MAD-01 审计时发现 | 补生成脚本，或改为从 OpenAPI 生成类型后移除该样本测试 |
| **D-04** | 形态 C（直接返回 DB 行）的端点改 SQL 会静默改变响应结构 | 本次审计 | 建模后必须加契约测试（响应字段集合断言） |
| **D-05** | `mcp.py`、`layout_gallery.py` 响应命名混合（camel + snake） | 本次审计 | 逐字段确认；不要假设统一风格 |

## 9. 审计方法与局限

**方法**
- 解析 `contracts/openapi/ipx-api-v1.json`，按 `/api/<第一段>` 归组模块
- 扫描 `services/api/routers/*.py`：定位声明该路径的 router、统计视图函数 / `dict(row)` / `response_model` / Pydantic 模型 / 命名风格
- 扫描 `desktop/src`(200 文件)、`web/src`(53)、`mobile`(30) 的字符串与模板字面量，归一化 `${...}` 后匹配到 OpenAPI 路径

**局限（影响结论精度）**
1. **前端引用统计可能偏低。** 动态拼接的路径（变量、数组、配置表）无法被字面量扫描捕获。209/380 是下限。
2. **「无前端引用」不等于无人调用。** `a2a`、`internal`、`costs` 等可能由 CLI、外部系统或服务间调用，需单独确认。
3. **未审计 `services/` 内其他消费者**（如 `services/mcp_server`、`services/harness_cli`、`scripts/`）。
4. **命名风格统计基于响应 dict 字面量的正则**，对 `dict(row)` 直接返回的端点无效（字段名来自 SQL，不在 router 里）。
5. **未运行任何测试或构建**，本报告为静态审计。
6. 未评估各模块响应模型的**字段数量**（工作量不仅看操作数，也看每个响应的字段数与嵌套深度）。

## 10. 下一步

1. 确认 D-01～D-05 的处理方式与排期
2. 确认「无前端引用」模块的调用方
3. 启动 **MAD-02-01**（plugins / auth / skills / devices / tool-approvals，54 个操作）
4. MAD-02-01 完成后按同样模式推进后续批次
