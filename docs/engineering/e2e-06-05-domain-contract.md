# E2E-06-05 Skill Domain Contract（冻结版）

> 依据：`docs/engineering/e2e-06-05-00-skill-audit.md`。
> 状态：**冻结**。后续 06-05-01 … 06-05-06 按本文件实现，不再改动对象边界。
> 原则：复用现有 Skill Registry（`skill_definitions` / `skill_versions`），
> 只扩列与新增来源关联表；不创建第二套 Registry。

## 1. 四个核心对象

```text
SkillIdentity (skill_definitions)         技能身份：谁、属于什么作用域
   │ 1
   ├── N SkillVersion (skill_versions)     不可变版本：内容 + 指纹 + 父版本
   │
   └── N SkillCandidate (skill_candidates) 待审核候选：可指向已有技能或新建技能
             │ N
             └── SkillCandidateSource      多来源证据：run / team_run / delivery / experience_session
```

### 1.1 SkillIdentity（复用 `skill_definitions`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 技能身份，跨版本不变 |
| `tenant_id` | UUID | 租户，RLS 依据 |
| `name` / `description` | VARCHAR | 选择器匹配用；`UNIQUE(tenant, name)` 不变 |
| `scope` | VARCHAR | **新增 `project`**；沿用 personal / agent / department / enterprise / public |
| `project_id` | UUID（新增） | `scope='project'` 时必填 |
| `owner_user_id` / `agent_id` / `department_id` | UUID | 由 scope 决定 |
| `status` | VARCHAR | `draft` / `published` / `archived`（不变） |
| `source` | VARCHAR | `manual` / `imported` / `learned`（不变） |
| `version` | INTEGER | **head 版本号**，历史以 `skill_versions` 为准 |

作用域冻结：

| 目标语义 | 本版取值 | 说明 |
| --- | --- | --- |
| 租户 / 组织级 | `enterprise` | 保持现有语义 |
| 项目级 | `project`（新增） | 只对同一 `project_id` 的 Run 可见 |
| Agent 级 | `agent` | 只对绑定的 Agent 可见 |
| 个人级 | `personal` | owner 可见 |
| 部门级 | `department` | 部门成员可见 |
| 团队级（agent team） | **暂不支持** | `agent_teams` 不是技能可见性实体；不把 department 冒充 team |

### 1.2 SkillCandidate（扩展 `skill_candidates`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 候选 ID |
| `tenant_id` | UUID | 租户 |
| `skill_id` | UUID（新增，可空） | 为空=新建技能；非空=为已有技能生成新版本 |
| `project_id` | UUID（新增，可空） | 项目级技能必填；来源必须同项目 |
| `run_id` | UUID（保留，可空） | 兼容 Learning v1；多来源以 `skill_candidate_sources` 为准 |
| `dedupe_key` | CHAR(64)（新增） | 候选去重键；`UNIQUE(tenant, dedupe_key)` |
| `name` / `description` | VARCHAR | 展示与匹配 |
| `purpose` | VARCHAR(500)（新增） | 这个技能解决什么问题 |
| `preconditions` | JSONB（新增） | 前置条件数组 |
| `steps` | JSONB（新增） | 有序步骤：`{order, action, tool?, expected?}` |
| `required_tools` | JSONB（新增） | 声明需要的工具（**只用于兼容性过滤，不授予权限**） |
| `expected_outputs` | JSONB（新增） | 预期产物 |
| `failure_handling` | TEXT（新增） | 失败处理（可来自 failure 经验） |
| `content` | TEXT | 注入正文（由结构化字段渲染，保留兼容） |
| `content_hash` | CHAR(64)（新增） | 正文指纹 |
| `confidence` | REAL（新增，0–1） | 规则置信度 |
| `score` / `evaluation_json` | 保留 | 静态评估结果 |
| `status` | VARCHAR | `pending` / `evaluated` / `changes_requested` / `published` / `rejected` |
| `review_reason` / `reviewed_by` | 保留 | 审核记录 |
| `published_skill_id` / `published_version_id`（新增） | UUID | 发布后回指 |

候选状态机：

```text
pending ──evaluate(pass)──► evaluated ──publish──► published
   │                            │
   │                            └──request_changes──► changes_requested
   └──reject──► rejected ◄──────┘
```

- `changes_requested` 是终态（修订会产生**新候选**，旧候选保留审计）；
- `published` 只能从 `evaluated` 进入；
- 候选永远不等于已发布技能。

### 1.3 SkillCandidateSource（新表）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 关联 ID |
| `tenant_id` | UUID | 租户 |
| `candidate_id` | UUID | FK → `skill_candidates(tenant_id,id)` |
| `source_type` | VARCHAR | `run` / `team_run` / `delivery` / `experience_session` |
| `source_id` | UUID | 来源对象 ID |
| `project_id` | UUID（可空） | 来源所属项目 |
| `evidence_ref` | VARCHAR(200) | 具体证据（`run_events` 序号、`dedupe_key`、commit id…） |
| `contribution` | VARCHAR(200) | 这个来源贡献了什么 |
| `created_at` | TIMESTAMPTZ | 关联时间 |

约束：

```sql
UNIQUE (tenant_id, candidate_id, source_type, source_id)
```

- 同一来源不能重复关联同一候选；
- 一个候选可关联多个来源；一个来源可关联多个候选；
- `project_id` 非空的候选，其所有来源的 `project_id` 必须一致；
- 来源必须属于当前租户（服务层校验 + RLS）。

### 1.4 SkillVersion（扩展 `skill_versions`）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | UUID | 版本 ID（不变） |
| `skill_id` / `version` | UUID / INTEGER | `UNIQUE(tenant, skill_id, version)` 不变 |
| `content_hash` | CHAR(64)（新增） | 规范内容指纹 |
| `parent_version_id` | UUID（新增，可空） | 基于哪个版本修改；首版为空 |
| `validation_status` | VARCHAR（新增） | `pending` / `passed` / `failed` |
| `status` | VARCHAR | `draft` / `published` / `archived` |

内容指纹（冻结算法）：

```text
content_hash = sha256( canonical_json({
    name, description, content,
    scope, project_id,
    required_tools: sorted(unique(tools))
}) )
```

版本不变量：

1. 已发布版本**不可 UPDATE / DELETE**（数据库触发器拒绝，不只靠代码约定）；
2. 修改已发布技能 = 新增版本，`parent_version_id` 指向当前 head 版本；
3. 回滚 = 以旧版本内容**新建**一个版本，父版本为当前 head；
4. 发布前必须 `validation_status='passed'`；
5. `skill_definitions.version` 与 `skill_versions` 的最大版本必须一致（由写入路径保证，测试覆盖）。

## 2. 数据迁移计划

按阶段拆成两个迁移，保持提交独立：

| 迁移 | 阶段 | 内容 |
| --- | --- | --- |
| `V145__skill_candidate_domain.sql` | 06-05-01 | 扩 `skill_candidates`（skill_id / project_id / dedupe_key / purpose / preconditions / steps / required_tools / expected_outputs / failure_handling / content_hash / confidence / published_version_id）；替换 `UNIQUE(tenant,run_id)` 为 `UNIQUE(tenant,dedupe_key)` 并回填；新建 `skill_candidate_sources`；`skill_definitions` 加 `project_id` + scope/project 约束 + 索引 |
| `V146__skill_version_contract.sql` | 06-05-04 | `skill_versions` 加 `content_hash` / `parent_version_id` / `validation_status` 并回填 hash；append-only 触发器（UPDATE/DELETE 拒绝） |

两份迁移都必须 Java 目录同步、`REQUIRED_SCHEMA_VERSION` 递增、迁移完整性检查通过。

## 3. 提取规则（06-05-02）

只从**结构化成功证据**提取，规则优先：

| 证据 | 允许产出 |
| --- | --- |
| 同项目内 ≥2 次成功的 Delivery（apply→commit→CI→merge 全链） | 1 个 `procedure` 候选（置信度 0.8），来源关联每个 Delivery |
| 1 次全链成功 Delivery | 1 个低置信候选（0.5），不自动评估通过 |
| `delivery.recovery_succeeded` | `failure_handling` 片段，可并入已有候选，不单独生成成功流程 |
| `review.completed` 且 0 Finding | 不能单独生成技能（缺少执行步骤） |
| 失败事件 | 只能写 `failure_handling`，不得生成成功流程 |

步骤来源必须是真实事件序列（`delivery.applied → committed → ci_verified → merged`），
不得用模型生成的"看起来合理"的步骤冒充。

## 4. 治理（06-05-05）

复用 `/api/learning/candidates` 体系，扩展：

| 动作 | 语义 |
| --- | --- |
| `evaluate` | 静态评估（现有 5 项 checks + steps/required_tools 完整性） |
| `publish` | 仅 `evaluated`；写 skill 身份或新版本；记录 `published_version_id` |
| `reject` | 终态 |
| `request_changes` | 终态 + 理由，修订生成新候选 |
| `archive` | 已发布技能的归档（identity 级） |

发布路径冻结：

- `candidate.skill_id IS NULL` → 新建 `skill_definitions`（version=1，source='learned'）
  + `skill_versions` v1（parent=NULL，validation_status='passed'）；
- `candidate.skill_id NOT NULL` → 为已有技能新建 `version = head+1`，父版本=当前 head 版本；
  **绝不原地修改**。

## 5. Registry 集成（06-05-06）

可见性 = scope 过滤 + 版本钉定 + 兼容性过滤：

1. `enterprise/public`：租户内全部 Run；
2. `project`：仅当 Run 解析出相同 `project_id`；
3. `agent`：仅绑定该 Agent；
4. `personal`：仅 owner；
5. `department`：仅部门成员。

兼容性：

- `required_tools` 逐项检查是否在本次 Run 的可用工具集合内；
- 任一缺失 → 技能标记 `blocked`（`reason=missing_tools:<name>`），**不注入**；
- 技能永不反向授予工具；技能正文里出现"调用某工具"不改变 Tool Policy。

## 6. API 契约（新增/变更）

| 方法 | 路径 | 变更 |
| --- | --- | --- |
| GET | `/api/learning/candidates` | 返回新字段；支持 `project_id`、`status` 过滤 |
| POST | `/api/learning/candidates/{id}/evaluate` | 评估包含 steps/required_tools 完整性 |
| POST | `/api/learning/candidates/{id}/decision` | `decision ∈ publish / reject / request_changes`；publish 支持新版本路径 |
| GET | `/api/learning/candidates/{id}/sources` | 来源列表 |
| POST | `/api/learning/candidates/{id}/sources` | 追加来源（幂等；跨租户/跨项目拒绝） |
| GET | `/api/skills/{id}/versions` | 返回 `content_hash` / `parent_version_id` / `validation_status` |

OpenAPI 快照与 TypeScript 类型必须随实现更新。

## 7. 验收标准（06-05-07）

1. 多 Run / 多 Delivery 贡献同一候选，来源可逐条回溯；
2. 跨租户、跨项目来源被拒绝；
3. 重复事件/重复来源幂等；
4. 已发布版本 UPDATE/DELETE 被数据库拒绝；
5. 新版本 `parent_version_id` 正确；
6. `content_hash` 稳定（同内容重复计算结果一致）；
7. 候选拒绝/要求修改不会被发布；
8. 归档技能不再被 Registry 选中；
9. `required_tools` 超出当前策略时技能被阻断且不注入；
10. 现有 338 个技能行为不回退（回归 `tests/test_capabilities.py`、`tests/test_agent_skills*`）。

## 8. 明确不做

- 不新建第二套 Skill Registry；
- 不把 `a2a_agent_skills` 合并进内部技能；
- 不支持"团队（agent_teams）级技能"——缺少可见性实体，留待单独设计；
- 不自动发布、不自动授予工具、不改 Team DAG / Change Review 状态机；
- 不引入模型"自动写技能"：LLM 只能归纳措辞，结论仍由规则决定。
