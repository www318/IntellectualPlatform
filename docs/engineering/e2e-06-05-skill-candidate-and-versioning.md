# E2E-06-05：Skill Candidate 与版本化学习

> 基线：`51d3f7e`（E2E-06-04，Schema V144）。
> 当前：Schema V146，迁移 138 个，双目录一致。
> 日期：2026-12-06。

## 1. 交付范围

| 阶段 | 交付 | 状态 |
| --- | --- | --- |
| 06-05-00 | 只读审计（`e2e-06-05-00-skill-audit.md`） | 已完成 |
| 06-05 Domain Contract | 冻结 Identity / Candidate / Source / Version | 已完成（`e2e-06-05-domain-contract.md`） |
| 06-05-01 | 候选领域字段、项目作用域、多来源表（V145） | 已完成 |
| 06-05-03 | 多来源 Evidence 服务与 API | 已完成 |
| 06-05-02 | 从 `experience_events` 规则提取候选 | 已完成 |
| 06-05-04 | 不可变版本（V146）：`content_hash` / `parent_version_id` / `validation_status` | 已完成 |
| 06-05-05 | 候选治理：evaluate / publish / reject / request_changes | 已完成 |
| 06-05-06 | Registry：project 作用域与 required_tools 兼容性 | 已完成 |
| 06-05-07 | 测试、契约与验收 | 本文件 |

## 2. 数据模型

### V145：候选域

- `skill_definitions` 增加 `project_id`，`scope` 增加 `project`；
- `skill_candidates` 增加 `skill_id` / `project_id` / `dedupe_key` /
  `purpose` / `preconditions` / `steps` / `required_tools` / `expected_outputs` /
  `failure_handling` / `content_hash` / `confidence` / `published_version_id`；
- 取消 `UNIQUE(tenant, run_id)` 与 `run_id NOT NULL`，改为
  `UNIQUE(tenant, dedupe_key)`；历史行按 `run_id` 回填去重键；
- 新表 `skill_candidate_sources`：
  `UNIQUE(tenant, candidate_id, source_type, source_id)`，
  复合外键 `(tenant_id, candidate_id)` 级联删除。

### V146：版本契约

- `skill_versions` 增加 `project_id` / `content_hash` / `parent_version_id` /
  `validation_status`；
- 历史版本按冻结字段集合回填指纹（`required_tools` 历史无快照，取空数组）；
- `skill_versions_append_only_trigger`：
  - `UPDATE` 一律拒绝；
  - 直接 `DELETE` 拒绝，只有技能身份被删除时允许级联清理。

## 3. 来源映射

一个候选可关联多个来源，一个来源可贡献多个候选：

| 来源类型 | 存在性校验 | 项目解析 |
| --- | --- | --- |
| `run` | `agent_runs` | `agent_runs.project_id` |
| `team_run` | `agent_team_runs` | `agent_team_runs.project_id` |
| `delivery` | `change_review_sessions` | `experience_events.session_id` 的 `project_id` |
| `experience_session` | `experience_events.session_id` | 同左 |

规则：

- 同一来源重复关联幂等返回 `created=false`；
- 跨租户来源在 RLS 下不可见，统一 404；
- 项目级候选的所有来源必须解析出同一 `project_id`，否则 422；
- 客户端传入的 `project_id` 只做一致性校验，服务端解析值才是权威。

## 4. 规则提取

只读 `experience_events`，不调用模型：

| 证据 | 产出 |
| --- | --- |
| 同项目 ≥2 条完整 `applied → committed → ci_verified → merged` | 1 个 procedure 候选，置信度 0.85 |
| 仅 1 条完整链路 | 1 个候选，置信度 0.5；静态评估不会通过 |
| `delivery.recovery_succeeded` | 只写 `failure_handling` |
| 失败事件 | 不生成成功流程 |

- 候选按 `(流程, project_id)` 去重，多次提取只追加来源；
- 步骤来自真实事件链的固定顺序，不伪造工具调用序列；
- 已发布/已拒绝/要求修改的候选不会被自动改写。

## 5. 版本与治理

- 发布路径：
  - `candidate.skill_id IS NULL` → 新建技能 v1；
  - `candidate.skill_id NOT NULL` → 已有技能 `head+1`，父版本为当前 head；
  - 已归档技能拒绝接收新版本；
- 发布前置条件：`status='evaluated'`、`score >= 0.6`、`confidence >= 0.6`；
- `changes_requested` 与 `rejected` 都是终态；
- 内容指纹覆盖 `name / description / content / scope / project_id / required_tools`，
  同内容重复计算结果稳定。

## 6. Registry 集成

- `scope='project'` 只对解析出相同 `project_id` 的 Run 可见；
- `required_tools` 来自技能 manifest（`required_tools` 或 `tools`）；
- 任一必需工具不在当前 Run 的可用工具集合（含 `requires_approval`）内：
  技能标记 `unavailable` + `missing_tools:<name>`，不进入注入列表；
- 技能永不反向授予工具，也不改变 Tool Policy。

## 7. 验证记录

| 检查项 | 结果 |
| --- | --- |
| Schema | V146 |
| 迁移数量 | 138 |
| 双目录一致性 | 通过（`diff` 无差异） |
| 相关回归 | `78 passed` |
| OpenAPI | 已导出，405 paths，`validate_contracts` 通过 |
| Web `tsc -b --noEmit` | 通过 |
| Desktop `tsc --noEmit` | 通过 |
| 已发布版本 UPDATE/DELETE | 数据库拒绝；技能删除级联仍可用 |
| 多来源 / 跨租户 / 跨项目 | 测试覆盖 |
| 单次成功不可发布 | 测试覆盖 |
| required_tools 缺失阻断 | 测试覆盖 |

测试文件：

- `tests/test_skill_candidates.py`：多来源、幂等、跨租户/跨项目、规则提取、治理终态；
- `tests/test_skill_versions.py`：指纹稳定性、父版本、不可变、发布新版本；
- `tests/test_skill_registry.py`：项目作用域、工具兼容性、归档不可选。

## 8. 明确不做

- 不创建第二套 Skill Registry；
- 不覆盖已发布版本；
- 不自动授予工具权限；
- 不自动发布未经验证的候选；
- 不重写 Memory 系统；
- 不修改 Team DAG / Change Review 状态机；
- 不使用模拟执行结果冒充真实 Skill Evidence；
- 本阶段不改 `IPX_SKILLS_ENABLED` / `IPX_LEARNING_ENABLED` 的默认值。
