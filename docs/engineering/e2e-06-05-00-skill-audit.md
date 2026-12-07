# E2E-06-05-00：Skill 系统只读审计

> 只读审计，不修改业务代码。
> 审计基线：`51d3f7e`（E2E-06-04），Schema V144。
> 日期：2026-12-06。

## 1. 结论

Skill 子系统**基础设施已存在且质量较高**：身份表、不可变版本快照、候选表、
静态评估、管理员发布、Agent 级绑定与版本钉定、Desktop Skills 页面都已落地。
缺的不是"再造一套 Registry"，而是四件事：

1. **来源映射**：`skill_candidates` 只有 `run_id`（且 `UNIQUE(tenant, run_id)`），
   无法表达"多个 Run / Delivery 共同贡献一个技能"；
2. **候选领域字段**：候选只有自由文本 `content`，没有 purpose / preconditions /
   steps / required_tools / expected_outputs / failure_handling；
3. **版本元数据**：`skill_versions` 没有 `content_hash` 与 `parent_version_id`，
   "发布 learned 技能"是**新建一行 skill_definitions**，不是给已有技能发新版本；
4. **作用域**：技能只有 personal / agent / department / enterprise / public，
   没有 project；而 06-04 已经证明项目级隔离是经验系统的核心约束。

## 2. 能力矩阵

图例：`EXISTING` 已实现且接线 / `VERIFIED` 有测试证据 / `PARTIAL` 实现不全 /
`IMPLEMENTED_NOT_CONNECTED` 有代码但默认关闭或无调用方 / `MISSING` 缺失。

| 能力 | 判定 | 证据 |
| --- | --- | --- |
| Skill 身份（租户内唯一名、启用开关） | EXISTING | `V032__answer_skills.sql:9-23`（`skill_definitions`，`UNIQUE(tenant,name)`） |
| Skill 作用域 | PARTIAL | `V033:15-47`：personal / agent / department / enterprise / public；**无 project** |
| 租户内可见性解析 | EXISTING | `services/agent_runtime/skills.py:49-102`（按 owner/agent/department 过滤） |
| 词法技能选择 | EXISTING | `skills.py:105-121`（name+description 关键词打分，确定性、无模型调用） |
| 总开关 | IMPLEMENTED_NOT_CONNECTED | `skills.py:25-27` `IPX_SKILLS_ENABLED` 默认 **false** |
| 不可变版本快照 | EXISTING | `V033:52-75`（`skill_versions`，`UNIQUE(tenant,skill_id,version)`；每次 create/update/rollback 追加） |
| 版本定钉执行 | EXISTING | `capabilities.py:226-233,278-289`（按 `skill_versions(version)` 回读正文） |
| 版本 `content_hash` | **MISSING** | `skill_versions` 无该列 |
| `parent_version_id` | **MISSING** | 回滚=写新版本，但未记录父版本 |
| 回滚到旧版本 | EXISTING | `routers/skills.py:340+`（生成新版本，不覆盖历史） |
| Skill Candidate 表 | EXISTING | `V035__skill_candidates.sql:8-32`（run_id、score、evaluation_json、published_skill_id） |
| Candidate 多来源 | **MISSING** | `UNIQUE(tenant, run_id)`：一个 Run 只能有一个候选，一个候选只能有一个 Run |
| Candidate 领域字段（steps/tools/预期输出/失败处理） | **MISSING** | 只有 `name/description/content/scope` |
| Candidate 项目作用域 | **MISSING** | 无 `project_id` |
| 规则提炼（Learning v1） | IMPLEMENTED_NOT_CONNECTED | `services/agent_runtime/learning.py:64-104`（仅 `agent_runs` + `agent_run_steps`；`IPX_LEARNING_ENABLED=false`） |
| 静态评估 | EXISTING | `learning.py:107-151`（5 项 checks，PASS_SCORE=0.6） |
| 审核/发布/拒绝 | EXISTING | `routers/learning.py:74-120`（仅 admin；发布调用 `create_learned_skill`） |
| 发布为"已有技能的新版本" | **MISSING** | `create_learned_skill` 总是**新建** skill（v1，source=learned） |
| Agent 技能绑定 | EXISTING | `V102:10-23`（`agent_skill_bindings`：agent+skill+version） |
| 能力解析（自动/显式选择 + 版本钉定） | EXISTING | `capabilities.py:289-390` |
| Skill 兼容性检查 | PARTIAL | 只有 `status`/`enabled`/scope/版本存在性；**无 required_tools 与工具策略比对** |
| Skill 不得扩权 | EXISTING（结构上） | 技能只是 prompt 文本，不携带工具授权（`skills.render`） |
| Skills UI（Desktop） | EXISTING | `desktop/src/app/pages/SkillsPage.tsx` |
| 候选 UI | EXISTING | 同上页面含学习候选区（`SkillsPage:163-327`） |
| A2A 技能声明 | EXISTING（独立域） | `V118:51-63` `a2a_agent_skills`（对外声明，不与内部 registry 合并） |
| 经验事件 → 技能 | **MISSING** | `experience_events` 目前只进 Memory 候选（06-02b），未接 Skill |

## 3. 现有数据模型

| 表 | 关键约束 | 现状 |
| --- | --- | --- |
| `skill_definitions` | `UNIQUE(tenant,name)`；scope/status/source；`version` 为 head 版本号 | 338 行 |
| `skill_versions` | `UNIQUE(tenant,skill_id,version)`；无 content_hash/parent | 338 行（与 head 1:1） |
| `skill_candidates` | `UNIQUE(tenant,run_id)`；status ∈ pending/evaluated/published/rejected | 1 行 |
| `agent_skill_bindings` | `UNIQUE(tenant,agent,skill)`，记录 `version` | 已接线 `capabilities` |
| `a2a_agent_skills` | A2A 对外技能声明 | 独立域，不参与内部选择 |

## 4. 现有 API（复用面）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET/POST | `/api/skills` | 列表 / 创建 |
| PATCH | `/api/skills/{id}` | 局部更新 → 追加新版本 |
| GET | `/api/skills/{id}/versions` | 版本历史 |
| POST | `/api/skills/{id}/rollback` | 回滚（写新版本） |
| GET/POST | `/api/learning/candidates` | 候选列表 / 从 Run 提炼 |
| POST | `/api/learning/candidates/{id}/evaluate` | 静态评估 |
| POST | `/api/learning/candidates/{id}/decision` | 发布 / 拒绝 |
| POST | `/api/agents/{id}/skills` | Agent 绑定技能（版本） |

## 5. 缺口与对应阶段

| 编号 | 缺口 | 处理阶段 | 是否新建表 |
| --- | --- | --- | --- |
| S1 | 候选多来源 | 06-05-03 | **是**：`skill_candidate_sources` |
| S2 | 候选领域字段（purpose/preconditions/steps/required_tools/expected_outputs/failure_handling） | 06-05-01 | 否（扩列） |
| S3 | 候选去重与多候选/来源 | 06-05-01/03 | 否（替换 run_id 唯一约束为 dedupe_key） |
| S4 | 版本 `content_hash` / `parent_version_id` | 06-05-04 | 否（扩列） |
| S5 | 发布为已有技能的新版本 | 06-05-04/05 | 否（新增发布路径） |
| S6 | project 作用域 | 06-05-01/06 | 否（扩 scope + project_id） |
| S7 | required_tools 与工具策略兼容性 | 06-05-06 | 否（registry 过滤） |
| S8 | 从 experience_events 规则提取技能 | 06-05-02 | 否（新模块） |

## 6. 安全现状

| 风险 | 现状 | 结论 |
| --- | --- | --- |
| Skill 自动扩权 | 技能只注入 prompt 文本，不携带工具授权 | 已覆盖 |
| 未审核自动发布 | `decision` 要求 status=evaluated 且 score≥0.6，且 admin | 已覆盖 |
| 已发布版本被覆盖 | 每次变更追加 `skill_versions`；rollback 也写新版本 | 已覆盖（缺 hash/parent 元数据） |
| 跨租户 | 全部表 RLS + `tenant_id` | 已覆盖 |
| 跨项目 | **无 project 概念** | 缺口 S6 |
| 模型生成内容冒充执行证据 | Learning v1 只用真实 `agent_run_steps`，模板化生成 | 已覆盖（但无来源映射，难审计） |
| 工具策略不匹配 | 无 required_tools 概念 | 缺口 S7 |

## 7. 建议实施顺序

```text
06-05-00 审计（本文件）
06-05 Domain Contract（docs/engineering/e2e-06-05-domain-contract.md）
06-05-01 数据模型：扩 skill_candidates / skill_versions / skill_definitions，新增 skill_candidate_sources
06-05-02 规则提取：experience_events → candidate（多步骤成功链）
06-05-03 多来源 Evidence + 幂等
06-05-04 版本化：content_hash / parent_version_id / 发布为新版本
06-05-05 治理：changes_requested / validate / publish / archive
06-05-06 Registry：project scope + required_tools 兼容性过滤
06-05-07 测试与实机验收
```

## 8. 遗留问题

1. `IPX_SKILLS_ENABLED` 与 `IPX_LEARNING_ENABLED` 默认关闭：验收环境需要显式开启；
   是否默认开启属于产品决策，本阶段不改默认值。
2. `a2a_agent_skills` 是独立对外声明域，本阶段**不合并**；如需统一，另立任务。
3. `skill_definitions.version` 是 head 版本号，历史以 `skill_versions` 为准；
   两者一致性目前靠写入路径保证，没有数据库级约束。
