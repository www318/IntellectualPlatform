# 09 · Agent → Harness 绑定与不可用适配器（B03 部分）

> 交付日期：2026-11-30。范围：把 Agent Definition 与 Harness/Model Profile 绑定起来，
> 在 Run 创建前拒绝不可执行的 Harness，并把组合写入版本快照与执行事件。
> **没有实现 OpenHands/Codex 的外部执行循环。**

## 1. 数据模型

`V050__agent_runtime_binding.sql` 给 `agent_definitions` 增加：

| 列 | 含义 |
| --- | --- |
| `harness_id` | 绑定的执行框架（可空；空 = 内置 native） |
| `model_profile_id` | 默认模型 Profile（可空；空 = Harness 默认 / 全局默认） |
| `system_prompt` | Agent 级系统提示词 |

两列都有 `(tenant_id, id)` 复合外键，跨租户绑定会在数据库层被拒绝。
`REQUIRED_SCHEMA_VERSION` 提升到 **50**，Java 迁移副本已同步。
价格草案顺延为 `drafts/V051`。

## 2. 新增/变更 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| PATCH | `/api/agents/{agent_id}` | 更新名称/描述/max_steps/Harness/Profile/系统提示词 |

规则：

- 写操作要求管理员。
- `harness_id` / `model_profile_id` 必须属于当前租户，否则 404。
- 显式传 `null` 会解绑；省略字段保持不变。
- 任何有效配置变化都会触发 `ensure_agent_version()` 生成新版本；
  无变化不会重复升版。
- 响应返回 `version`、`agent_version_id` 与完整 `config`。

## 3. Harness 选择与失败语义

新增 `services/agent_runtime/harness.py`：

- `HarnessAdapter`：当前暴露 `planner()` 规划接缝；native 适配器复用现有 LLM 规划器。
- `adapter_for(kind)`：只注册了 `native`；其他类型抛 `HarnessUnavailable`。
- `resolve_harness()`：读取 Agent → Harness/Profile 的配置、能力与启停状态。

执行前行为：

- 新 Run 在写入 `agent_runs`/`execution_runs` **之前**解析 Harness。
- Harness 类型未接入 → HTTP 400，说明"尚未接入执行适配器"。
- Harness 已停用 → HTTP 400，提示先在 Harness Center 启用。
- 失败不会留下 Run 记录，不会产生"永远无法执行"的僵尸 Run。
- 恢复已有 Run 时仍使用 native 规划接缝，避免配置变更阻断恢复。

## 4. 版本与事件

- `agent_versions` 现在会记录 `harness_id` / `model_profile_id` / `system_prompt`。
- `agent_runs.definition_snapshot` 包含上述字段 + 工具列表；本次运行**实际生效**的模型另记为 `run_model_profile_id`。
- 首个 `execution.run.*` 事件 payload 增加 `harness_id` / `harness_kind` / `model_profile_id` / `model`。
- 事件与快照既能证明"配置是什么"，也能证明"这次运行用了哪个模型"。

## 4.1 按 Profile 调用模型

- 桌面端 AI 对话框可以按次选择模型：请求体新增 `model_profile_id`。
- 生效顺序：**请求指定 > Agent 绑定 > Harness 默认 > 平台默认模型**（`IPX_CHAT_*` 环境变量）。
- `services/model_gateway/client.py` 新增 `profile_client()`：按 Profile 取模型名、按 Provider 取端点，
  密钥仍只从 `auth_ref` 指向的环境变量读取，数据库不落密钥。
- 解析出的客户端注入规划器（`planner_for(client=...)`）与回答链路（`knowledge_answer(client=...)`），
  规划与回答因此都按选中的模型执行。
- 跨租户的 Profile 返回 404；已停用的 Profile 返回 400；Profile 不可用时退回平台默认模型，不让对话失败。
- 恢复旧 Run 时沿用该 Run 快照里记录的 `run_model_profile_id`，不会在续跑时换模型。

## 5. 验证

- `pytest tests/test_agent_harness.py -q` → **2 passed**
  - 绑定 native Harness + Profile 后版本为 v2，Run 快照与事件包含 Harness；
  - codex Harness 与停用 Harness 均返回 400，且不创建 Run；
- `pytest tests/test_chat_model_selection.py -q` → **4 passed**
  - 请求指定的 Profile 记入 Run 快照与事件；未指定时用 Agent 绑定；
  - 未知 / 停用 / 跨租户 Profile 分别被 404 / 400 / 404 拒绝。
- 全量 `pytest tests/ -q` → **681 passed, 2 skipped**。
- OpenAPI 快照更新为 **148 paths / 193 ops**；路由附录 **195 条**。
- `npm run typecheck` 未受影响（本轮无 Desktop 改动）。

## 6. 未完成

| 项 | 现状 |
| --- | --- |
| 外部 Harness 执行循环 | 只有 native；Codex/OpenHands 明确拒绝 |
| 单 Profile 的主备模型 | Profile 只绑定一个模型，没有平台级 fallback 链 |
| Agent 配置 UI | 只有 API；Desktop/Web 还没有 Harness/Profile 选择器 |
| 恢复 Run 的 Harness 一致性 | 恢复走 native 接缝，未按历史快照重建适配器 |
| Harness 版本化 | 只能停用，不能并存同名多版本 |

## 7. 下一步

1. Desktop `D06`：Agent 注册表增加 Harness/Profile 绑定与版本查看。
2. Model Profile 增加主备模型与按 Profile 的重试策略。
3. native Adapter 抽出完整的 `start/step/cancel/resume/emit` 接口。
4. 再评估 Codex/OpenHands Adapter。
