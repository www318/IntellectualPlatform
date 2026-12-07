# E2E-06-06：Skill Evaluation 与版本治理

> 基线：E2E-06-05（Schema V146，提交 `82b61a0`）。
> 当前：Schema V147，迁移 139 个，双目录一致。
> 日期：2026-12-06。

## 1. 阶段目标

06-05 已冻结「不可变版本」，但版本创建时的 `validation_status` 只是一次性结论，
无法回答：这个旧版本现在是否仍然自洽？工具注册变化后是否还能复验？回滚后的新版本
是否重新验证过？

06-06 补齐：

1. 版本自己的 `required_tools` 快照，指纹复算不依赖当前定义；
2. 只追加的 `skill_version_evaluations`，每次验证都留痕；
3. 静态验证器：指纹、父链、作用域目标、内容结构、工具声明；
4. 版本创建后自动验证；候选发布前额外做预检门禁；
5. 版本详情、复验、评估历史 API。

## 2. 数据模型（V147）

`skill_versions` 新增：

| 字段 | 作用 |
| --- | --- |
| `required_tools JSONB DEFAULT '[]'` | 版本自己的工具声明快照 |

- 历史版本保持空数组，以匹配 V146 回填的指纹；验证器对空快照回退到当前 manifest 复算。
- 历史缺失的 `parent_version_id` 按 `version-1` 回填，父链验证不再误伤旧数据。

新表 `skill_version_evaluations`：

| 字段 | 说明 |
| --- | --- |
| `skill_id` / `version_id` / `version` | 被验证版本 |
| `content_hash` | 验证时版本的指纹 |
| `verdict` | `passed` / `failed` |
| `score` | 关键检查通过率 |
| `checks` | 每项检查的结论与证据 |
| `evaluator_id` / `note` | 触发者与说明 |

约束：

- 只追加：`UPDATE` 一律拒绝；直接 `DELETE` 拒绝，只有版本随技能级联删除时允许清理；
- RLS 与租户隔离；
- 复合外键保证评估不会挂到别的租户或版本。

## 3. 验证规则

关键检查（任一失败 → `failed`）：

| 检查 | 内容 |
| --- | --- |
| `hash_integrity` | 用版本快照复算 `content_hash`；空工具快照回退当前 manifest |
| `parent_lineage` | v1 无父版本；vN 父版本必须存在且为 v(N-1) |
| `scope_target` | personal/agent/department/project 目标属于当前租户；enterprise/public 不得绑定目标 |
| `content_structure` | 名称符合技能命名规则；正文 1–20000 字符 |

辅助检查（记录但不影响 verdict）：

- `required_tools_known`：工具是否仍在 `tool_definitions` 启用；
- `status_consistency`：发布版本的 `validation_status` 是否为 `passed`。

## 4. API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/skills/{id}/versions/{version}` | 版本详情 + 最近一次评估 |
| POST | `/api/skills/{id}/versions/{version}/evaluate` | 复验，追加记录 |
| GET | `/api/skills/{id}/versions/{version}/evaluations` | 评估历史 |

- 所有新版本（手工创建、更新、导入、回滚、候选发布、技能包导入）都会在
  `versioning.snapshot` 内自动写入一次验证记录；
- 候选发布前执行 `preflight`：只检查作用域目标、内容结构和工具声明；
  失败返回 422，并在 `detail.checks` 中给出证据，不创建版本。

## 5. 回滚审计

回滚仍然创建新版本，不覆盖历史：

- 新版本 `parent_version_id` 指向当前 head；
- `change_note` 保留操作者填写的回滚原因；
- 自动验证记录与版本在同一事务内写入；
- `skill_definitions.version` 与最新版本号一致。

## 6. 验证记录

| 检查项 | 结果 |
| --- | --- |
| Schema | V147 |
| 迁移数量 | 139 |
| 双目录一致性 | 通过 |
| 相关回归 | 68 passed |
| OpenAPI | 408 paths，契约校验通过 |
| Web / Desktop `tsc` | 均通过 |
| 版本创建自动验证 | 测试覆盖 |
| 指纹篡改 / 父链断裂 | 判定 failed |
| 评估记录不可改 | 数据库拒绝 UPDATE/DELETE |
| 候选空正文发布 | 422 门禁 |
| 回滚审计 | 新版本 + 父链 + 原因 + 验证记录 |

测试文件：`tests/test_skill_evaluation.py`。

## 7. 明确不做

- 不做 Skill Effectiveness 归因（06-07）；
- 不自动提升未验证版本；
- 不修改 Tool Policy 或授予工具权限；
- 不改变 06-05 的候选审批状态机；
- 不重写 Memory / Experience 系统。
