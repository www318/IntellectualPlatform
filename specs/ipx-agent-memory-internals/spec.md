# 多 Agent 与记忆系统：补齐底层能力 + 原则页 — 实施规格

- 状态：待审批
- 日期：2026-12-01
- 范围：`services/agent_runtime`、`services/api/routers/agent.py`、桌面端两个「实现原理」页面
- 参照：cchaha.ai `/internals/agent-internals` 与 `/internals/memory-internals` 的信息结构
- 明确排除：Web 端页面、团队记忆云同步、LLM 相关记忆选择器、异步（后台）子 Agent 执行器

## 1. 目标

1. 补齐三处真实缺口：子 run 的工具池全局禁止层、记忆替代（近重复收敛）、显式记忆与自动提取的互斥。
2. 在桌面端新增两页「实现原理」，版式参照 cchaha（模块表、流程图、常量表），**只描述 IPX 已实现的行为**，不写规划中的能力。
3. 不改动既有公开 API 的请求/响应形状；不新增数据表、不新增迁移。

## 2. 现状结论（已核实）

| 位置 | 结论 |
| --- | --- |
| `services/api/routers/agent.py:1103` `execute_agent_run` | 单次运行的唯一入口，已支持 `existing_run_id/parent_run_id/delegation_depth/sandbox_profile` |
| `services/api/routers/delegation.py:156` | 委派接口：创建 parent/child 两个 run，child 强制 `sandbox_profile='restricted'`、`max_risk_level='MEDIUM'`，写入 `agent_delegations` |
| `services/agent_runtime/tool_policy.py:32` | 工具池仅两层：风险上限 + 审批排除 + Agent 绑定白名单；没有「子 run 全局禁止工具」层 |
| `services/agent_runtime/team.py:162` | 团队 Supervisor 生成子任务，按依赖层级并发执行，`supervisor_run_id` 作为子 run 的 `parent_run_id` |
| `services/agent_runtime/memory.py:128` | `store_memory` 只按 `content_hash` 去重；近重复记忆会并存并同时被注入 |
| `services/agent_runtime/memory.py:282` | 自动提取已存在（LLM、置信度 0.78–1、脱敏、8 条上限、按类型 TTL） |
| `services/api/routers/agent.py:1351,1483,1848` | 显式短语提取后仍会安排一次 LLM 自动提取，两者可能重复写同一事实 |
| `services/context_engine/bundle.py:281` | 记忆以 `preferences` 段注入，预算 1500 字符，超出计入 `dropped` |
| `deployments/postgres/migrations/V034__agent_memory.sql:10` | `agent_memories.status` 约束仅 `active/deleted`；无 `description/scope/team` 字段 |
| `desktop/src/router.ts:7`、`desktop/src/modes.ts:93`、`desktop/src/pages.ts:86` | 桌面端视图 = 路由枚举 + 导航分组 + `index.html` panel + `renderPage` 分支 |

## 3. 关键决策

- **D1 全局禁止层只作用于受限子 run**：`ask_user` 会让子 run 停在 `waiting_input`，父委派只能记为 `blocked`；澄清应由父 Agent 发起。标准 run 不受影响。
- **D2 记忆替代用 `status='deleted'`**：不新增枚举值、不加迁移；新记忆与同 kind 旧记忆词元重叠 ≥0.8 时软删旧行，保留新行。
- **D3 提取记忆不替代显式记忆**：`source='extracted'` 的新记忆遇到 `source='explicit'` 的旧记忆时只新增不替代，避免模型归纳覆盖用户原话。
- **D4 互斥粒度是单个 run**：本次 run 若已由 `remember_from_question` 写入记忆，则跳过该 run 的 LLM 自动提取；跨 run 不设全局锁。
- **D5 原理页是静态文档视图**：数据全部写死在 `views/internals.ts`，不读取后端；页面标注「核对时间 2026-12-01」与对应源文件路径，避免展示未实现能力。

## 4. 详细变更

### 4.1 后端

**`services/agent_runtime/tool_policy.py`**

- 新增常量：`SUBRUN_DISALLOWED_TOOLS = frozenset({"ask_user"})`，注释说明 D1。
- `filter_tools(...)` 新增关键字参数 `disallowed_tools: Iterable[str] | None = None`；条件追加 `and tool.get("name") not in disallowed`。
- `apply_sandbox(policy, "restricted")` 返回值追加 `"disallowed_tools": sorted(SUBRUN_DISALLOWED_TOOLS)`；`standard` 分支返回值不变。
- 模块 docstring 补充三层过滤顺序：全局禁止 → 风险/审批沙箱 → Agent 绑定白名单。

**`services/api/routers/agent.py`**

- 第 1230 行 `filter_tools(...)` 调用追加 `disallowed_tools=policy.get("disallowed_tools")`。
- 第 1351 行改为 `explicit_memories = remember_from_question(...)`。
- 第 1483、1848 两处 `schedule_run_extraction(...)` 外层加 `if not explicit_memories:`；保持既有 `try/except` 结构。

**`services/agent_runtime/memory.py`**

- 新增常量 `SUPERSEDE_OVERLAP = 0.8`、`SUPERSEDE_MIN_CHARS = 6`。
- 新增 `_term_overlap(left: str, right: str) -> float`：基于现有 `_terms()` 的包含度（交集 / 较短一侧词元数），用于判断新记忆是否覆盖了旧记忆。
- `store_memory(...)`：
  - 去重查询改为一次取回同 owner、同 `agent_id`（`IS NOT DISTINCT FROM`）、同 `kind`、`status='active'` 的候选行（`id, content, source`）。
  - 命中 `content_hash` 相同 → 返回 `None`（行为不变）。
  - 否则对每条候选计算 `_term_overlap`；当新内容长度 ≥6、旧内容长度 ≥6、重叠 ≥0.8，且不是「新为 extracted、旧为 explicit」时，执行 `UPDATE agent_memories SET status='deleted', updated_at=CURRENT_TIMESTAMP WHERE id=? AND status='active'`。
  - 再执行原有 INSERT 并返回新 id。

### 4.2 桌面端

**`desktop/src/router.ts`**

- `ViewName` 联合类型追加 `"agent-internals" | "memory-internals"`。
- `APP_SLUGS` 追加 `"agent-internals": "agent-internals"`、`"memory-internals": "memory-internals"`。

**`desktop/src/modes.ts`**

- 知识组 `memory` 之后追加 `{ view: "memory-internals", label: "记忆系统实现", icon: ICONS.memory, desc: "写入、检索、注入与过期" }`。
- Agent 组 `teams` 之后追加 `{ view: "agent-internals", label: "多 Agent 实现", icon: ICONS.agents, desc: "委派路径、工具池与父子运行" }`。

**`desktop/index.html`**

- 第 130 行 `data-panel="memory"` 后追加 `<section class="view" data-panel="memory-internals"></section>`。
- 第 112 行 `data-panel="teams"` 后追加 `<section class="view" data-panel="agent-internals"></section>`。

**`desktop/src/pages.ts`**

- 从 `./views/internals` 导入 `renderAgentInternals`、`renderMemoryInternals`。
- `EXTRA_VIEWS` 追加两项。
- `renderPage` 增加两个 `case`，直接返回静态 HTML。

**`desktop/src/views/internals.ts`（新文件）**

- `renderAgentInternals()`：页头（标题、一句话摘要、`<a href="#/app/teams">打开 Agent 团队</a>`）+ 六个区块：
  1. 架构总览：模块表（入口 / 委派 / 团队 / 工具策略 / 后台调度 / 审计），列「职责 + 源文件」。
  2. 三条生成路径：同步委派、团队 Supervisor、定时后台调度，对比触发条件与隔离方式。
  3. 工具池三层过滤：文字流程 + `filter_tools` 代码片段（与实现一致）。
  4. 父子 run 与约束：`parent_run_id`、深度 0–4、`restricted` 钳制、超时、审计行。
  5. 关键常量表：`MAX_DELEGATION_DEPTH=4`、`IPX_MAX_DELEGATION_DEPTH` 默认 1、`IPX_DELEGATION_TIMEOUT_SECONDS` 默认 120、`SANDBOX_MAX_RISK=MEDIUM`、子 run 禁止 `ask_user`。
  6. 入口：Agent Board、Agent 团队、Agent Timeline。
- `renderMemoryInternals()`：页头（`<a href="#/app/memory">打开上下文与记忆</a>`）+ 六个区块：
  1. 整体架构：模块表（`memory.py` / `bundle.py` / `routers/memory.py` / 迁移 V034+V069 / 桌面记忆页）。
  2. 数据模型：`agent_memories` 字段表 + 七种 `kind` 与四种 TTL。
  3. 写入：显式短语（4 条模式、置信度 0.6、TTL 90 天）→ 自动提取（LLM、0.78–1、8–500 字、脱敏、每轮 8 条）→ 手动 API；去重与替代规则。
  4. 读取与注入：作用域规则、`rank_memories` 打分项（重叠 + 0.12 + 0.08 + 0.04、阈值 0.16、上限 6）、`preferences` 段 1500 字符预算。
  5. 寿命与互斥：>30 天新鲜度提示、过期过滤、单 run 互斥（D4）。
  6. 关键常量表：`MAX_CONTEXT_MEMORIES=20`、`MAX_RECALL_MEMORIES=6`、`MAX_CONTENT_CHARS=2000`、`DEFAULT_TTL_DAYS=90`、`IPX_AGENT_MEMORY_AUTO_EXTRACT`。
- 两个函数共用一个本地 `section()` 拼装器；内容用 `<section class="doc">` 结构。

**`desktop/src/style.css`**

- 追加 `.doc` / `.doc-section` / `.doc-index` / `.doc-code` / `.doc-meta` 五个类，使用现有 CSS 变量（`--muted`、`--border`、`--panel` 等），等宽字体用 `var(--mono, ui-monospace)`；不引入新颜色。

**`desktop/src/views/enterprise.ts`**

- `renderMemory` 的 `epHead` 操作区追加 `<a class="btn" href="#/app/memory-internals">实现原理</a>`。

### 4.3 测试

- 新增 `tests/test_agent_tool_pool.py`（纯单元，无 DB）：
  - `filter_tools` 传 `disallowed_tools=["ask_user"]` 时剔除该工具。
  - `apply_sandbox(policy, "restricted")` 产出 `disallowed_tools == ["ask_user"]`；`standard` 不含该键。
- `tests/test_agent_memory.py` 追加两个用例：
  - 近重复：先存「每周五下午做版本回归」，再存「每周五下午做版本回归与压测」→ 旧记录 `status='deleted'`，`load_memories` 仅返回新记录。
  - 保护显式：`source='explicit'` 的旧记忆不会被 `source='extracted'` 的近重复新记忆替代，两者都可读。

## 5. 验证

1. `cd desktop && npx tsc --noEmit` 通过。
2. `python -m pytest tests/test_agent_tool_pool.py tests/test_agent_memory.py -q` 通过（需要本地 PostgreSQL 55432，与 `tests/conftest.py` 一致）。
3. 桌面端手动检查：`#/app/agent-internals`、`#/app/memory-internals` 可从侧栏进入；页面无占位/未实现文案；「上下文与记忆」页可跳到记忆原理页。

## 6. 风险

- 记忆替代会软删旧行，若两条记忆表述相近但语义不同（同一 kind 内）可能误删。缓解：阈值 0.8 + 同 kind + 同 agent 作用域 + 显式保护规则；软删可通过 `status` 恢复。
- 子 run 去掉 `ask_user` 后，依赖澄清的子 Agent 会直接失败而不是挂起；委派返回 `child_status=failed`，由父 Agent 重新提问。这是有意收紧。
