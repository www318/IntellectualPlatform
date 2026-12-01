# 08 · Harness Center（B02 + D05）

> 交付日期：2026-11-30。范围：Harness / 模型注册 API，以及 Desktop 专业模式的
> Harness Center 配置页。**只登记与配置，不执行外部 Harness。**

## 1. 边界

| 概念 | 描述 | 现状 |
| --- | --- | --- |
| Model Provider | 模型供应商端点（OpenAI 兼容、Anthropic 等） | ✅ 可配置 |
| Model Profile | 供应商下的具体模型 + 参数 + 上下文窗口 | ✅ 可配置 |
| Harness | 执行框架及其能力（streaming/tools/checkpoint/resume/approval） | ✅ 可登记 |
| Harness Adapter | 真正驱动 OpenHands/Codex 的运行时 | ⛔ 未实现 |
| Agent 绑定 | `agent_versions.harness_id/model_profile_id` | ⛔ 仍为空 |

设计约束：

- Provider/Profile 与 Harness 分离；一个 Harness 可切换多个 Profile。
- 凭证只接收**引用名**（环境变量/secret manager key），接口拒绝疑似密钥值的字段。
- `base_url` 只接受 `http(s)://`，并去掉尾部 `/`。
- 所有写接口要求管理员；读接口对当前租户的已认证用户开放。
- 所有表继续使用 `tenant_id + RLS`，没有新增数据库服务。

## 2. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/model-providers` | 供应商列表 |
| POST | `/api/model-providers` | 新建供应商（管理员） |
| GET | `/api/model-profiles` | Profile 列表（带 provider 名） |
| POST | `/api/model-profiles` | 新建 Profile（管理员） |
| GET | `/api/harnesses` | Harness 列表（含 capabilities、默认 Profile） |
| POST | `/api/harnesses` | 新建 Harness（名称 + 版本唯一） |
| PATCH | `/api/harnesses/{id}` | 改名/描述/默认 Profile/能力/启停 |

校验点：

- `auth_ref` 只允许环境变量风格的标识符；不接收 `sk-...` 这类值。
- Harness `kind` 小写字母/数字/连字符；`version` 限制为字母数字与 `._-`。
- capabilities 去重、限制长度；最多 20 个。
- Harness 引用的 Profile 必须属于当前租户，否则 404。
- Harness 重名冲突返回 409，不泄露其他租户数据。

## 3. Desktop Harness Center

路由：`#/professional/harnesses`，位于 Professional → 配置。

页面能力：

- 指标：Harness 数、启用数、供应商数、Profile 数。
- 智能提示：无供应商 / 无 Harness / 有 Harness 未绑定模型，分别给出下一步。
- Harness 列表：类型、版本、能力、默认模型、启停状态；支持一键启用/停用。
- 新建 Harness：名称、类型（native/openhands/codex/custom）、版本、描述、
  默认 Profile、能力勾选。
- 模型供应商 / Profile：独立表单；Profile 必须选择当前租户的供应商。
- 空状态与 403 错误原样展示；命令面板和侧栏都能进入。

## 4. 验证

- `pytest tests/test_harnesses.py -q` → **2 passed**
  - Provider → Profile → Harness 全链路；
  - base_url 规范化、auth_ref 校验、capabilities 去重；
  - PATCH 能力与启停；
  - 重名 409；跨租户引用 404、列表隔离。
- `npm run typecheck`、`npm run build` → 通过。
- `pytest tests/ -q` → **679 passed, 2 skipped**（含 V049 迁移同步）。
- Harness Center 用真实 `renderHarnesses` 输出做 1440px 静态截图，布局无溢出。
- OpenAPI 快照更新为 **142 paths / 185 operations**；路由附录 187 条。

## 5. 未完成

- Harness Adapter 不执行任何外部框架；创建 Harness 不会改变 Agent 的实际运行。
- Agent 编辑器还没有 Harness/Profile 选择器，`agent_versions` 的对应字段仍为 NULL。
- 没有删除接口与版本化 Harness；停用代替删除。
- 没有“测试模型连通性”按钮；Provider 配置不校验密钥是否可用。
- 没有预算/限流字段，价格与成本仍属 V051 草案。

## 6. 下一步

1. `B03`：实现 native Harness Adapter 接口（start/step/cancel/resume/emit），先驱动现有 Agent Loop。
2. Agent 版本写入时读取 Agent 绑定的 Harness/Profile；Run 快照记录组合。
3. Provider 连通性测试与模型列表拉取（只对管理员）。
4. 再考虑接入 OpenHands/Codex Adapter。
