# 多 Agent / 记忆原理页 — 任务清单

> 依赖顺序执行；每步完成后跑局部检查，最后统一验证。

## T1 工具池全局禁止层

- [x] `services/agent_runtime/tool_policy.py`：新增 `SUBRUN_DISALLOWED_TOOLS`；`filter_tools` 增加 `disallowed_tools` 参数；`apply_sandbox` 在 `restricted` 下返回该清单；docstring 改为三层过滤。
- [x] `services/api/routers/agent.py:1230`：调用 `filter_tools` 时传入 `policy.get("disallowed_tools")`，并在只读模式重建策略前保留清单。
- 完成标准：标准 run 仍可见 `ask_user`；restricted 子 run 的工具池不含 `ask_user`。（已由 `tests/test_agent_tool_pool.py` 覆盖）

## T2 记忆替代与提取互斥

- [x] `services/agent_runtime/memory.py`：新增 `SUPERSEDE_OVERLAP`、`SUPERSEDE_MIN_CHARS`、`_term_overlap`；`store_memory` 合并去重查询与近重复软删，保留「extracted 不替代 explicit」规则。
- [x] `services/api/routers/agent.py:1354`：接收 `remember_from_question` 返回值。
- [x] `services/api/routers/agent.py:1488,1854`：仅在本次 run 未写显式记忆时安排自动提取。
- 完成标准：近重复只保留一条 active；显式记忆不被提取结果覆盖；显式写入后不再触发 LLM 提取。

## T3 后端测试

- [x] 新增 `tests/test_agent_tool_pool.py`：禁止层、受限沙箱、标准 run 三个用例。
- [x] `tests/test_agent_memory.py`：追加近重复替代、显式保护两个用例。
- 完成标准：`python -m pytest tests/test_agent_tool_pool.py tests/test_agent_memory.py tests/test_delegation.py tests/test_agent_runtime.py -q` → 20 passed。

## T4 桌面端路由与入口

- [x] `desktop/src/router.ts`：`ViewName` 与 `APP_SLUGS` 增加两个视图。
- [x] `desktop/src/modes.ts`：知识组、Agent 组各加一个入口。
- [x] `desktop/index.html`：新增两个 `data-panel` 容器。
- [x] `desktop/src/pages.ts`：导入渲染函数、加入 `EXTRA_VIEWS`、补 `renderPage` 分支。
- 完成标准：两个路由可直达，侧栏可见且不落到占位页。

## T5 原理页内容

- [x] 新增 `desktop/src/views/internals.ts`：`renderAgentInternals` 与 `renderMemoryInternals` 各七个区块，全部引用真实文件与常量，并列出尚未实现的机制。
- [x] `desktop/src/enterprise.css`：追加 `.doc*` 文档样式，只使用既有 token。
- [x] `desktop/src/views/enterprise.ts`：`renderMemory` 页头加「实现原理」链接。
- 完成标准：`npx tsc --noEmit` 通过；页面无「未实现/规划中」的能力冒充已实现。

## T6 统一验证

- [x] `cd desktop && npx tsc --noEmit`（无输出，通过）。
- [x] `python -m pytest tests/test_agent_tool_pool.py tests/test_agent_memory.py tests/test_delegation.py tests/test_agent_runtime.py -q`（20 passed）。
- [ ] 手动走查两个页面与页面间跳转（需要登录本地 API 才能启动桌面端）。
