# IPX Web Engineering Skill · 任务清单

> 对应规格：`docs/specs/ipx-web-engineering-skill/spec.md`
> 执行顺序：语料快照 → 迁移 → 分词 → 导入 → 服务层 → 上下文 → HTTP → P0 验收 → P1 → P2
> 约束：不引入 npm 运行时依赖；不自动跟随上游；不把指南变成 277 条技能；指南失败不阻断 run

## [ ] 任务 1：冻结上游语料快照

**文件**

- 新增 `vendor/modern-web-guidance/<commit>/SOURCE.json`
- 新增 `vendor/modern-web-guidance/<commit>/LICENSE`
- 新增 `vendor/modern-web-guidance/<commit>/NOTICE`
- 新增 `vendor/modern-web-guidance/<commit>/guides/*.md`
- 保留上游 `SKILL.md` 作为参考

**改动**

1. 选定一个明确的上游 commit，不使用 `main` 分支浮动内容。
2. `SOURCE.json` 写入 `repository`、`commit`、`license`、`fetched_at`、`tarball_sha256`、`guide_count`。
3. `NOTICE` 说明来源、许可证与 IPX 的修改（如有）。
4. 不修改指南正文；如需删减，单独记录在 `SOURCE.json.notes`。

**验收**

- 目录内文件数量与 `SOURCE.json.guide_count` 一致。
- Apache-2.0 归属信息完整。
- `git status` 只包含预期新增文件。

## [ ] 任务 2：新增迁移 V070

**文件**

- 新增 `deployments/postgres/migrations/V070__web_guidance.sql`
- 同步新增 `services/identity-java/src/main/resources/db/migration/V070__web_guidance.sql`
- 修改 `services/api/database.py::seed_agent_platform`

**改动**

1. 建立 `guidance_releases`：release 元数据、commit、manifest 哈希、guide_count、status、导入时间。
2. 建立 `guidance_guides`：slug、title、summary、body、fallback、tags、technologies、environments、applies_to、baseline、checks、safety、source、content_hash、char_count；`UNIQUE(release_id, slug)`。
3. 建立 `guidance_tenant_settings`：租户开关、固定 release、search_limit、budget_chars；启用 RLS 与 `tenant_isolation` 策略。
4. 全局语料表授予 `ipx_app` 仅 `SELECT`；不授予写权限。
5. 更新 `skill_definitions_source_check`，允许 `source='guidance'`。
6. 为每个租户种入 `web-engineering-guidance` 技能：`scope='enterprise'`、`status='published'`、`source='guidance'`、`enabled=FALSE`，正文以规格 §4.6 为准。
7. 为种子技能写入一条 `skill_versions` 快照（v1，`change_note='seed web guidance skill'`）。
8. `seed_agent_platform` 对新租户执行同样的技能种入；P1 工具在任务 9 中补种。

**验收**

- 迁移可在空库与已有库上重复执行（`IF NOT EXISTS` / `DROP CONSTRAINT IF EXISTS`）。
- `guidance_tenant_settings` 的 RLS 策略与现有 `skill_definitions` 一致。
- 新租户初始化后存在技能行但默认关闭。
- `information_schema` 中三张表字段与规格一致。

## [ ] 任务 3：分词共享化

**文件**

- 新增 `services/text_terms.py`
- 修改 `services/agent_runtime/skills.py`
- 修改 `tests/test_skills.py`

**改动**

1. 把 `skills.py::_keywords` 的实现原样迁到 `services/text_terms.py::terms`。
2. `_keywords` 改为委托 `terms`，签名与返回类型不变。
3. 保留 `_STOP_CHARS`、`_CJK_RUN`、`_LATIN_WORD` 的语义，不优化、不改阈值。
4. 增加测试：中文 bigram、单字停用词、拉丁词最小长度、空字符串。

**验收**

- 现有技能选择结果完全不变。
- `tests/test_skills.py` 全绿。
- `services/agent_runtime/skills.py` 不再包含重复的分词实现。

## [ ] 任务 4：实现语料导入脚本

**文件**

- 新增 `scripts/import_web_guidance.py`
- 复用 `packages/skill_sdk/manifest.py::parse_front_matter`
- 新增 `tests/test_web_guidance_import.py`

**改动**

1. 校验快照目录：`SOURCE.json`、`LICENSE`、`NOTICE`、`guides/`。
2. 按规格 §4.5 解析 slug、title、summary、tags、technologies、environments、applies_to、baseline、fallback、checks。
3. 执行安全清洗：代码块外剥离 `<script>/<iframe>/<style>` 与事件属性；扫描可疑提示注入短语写入 `safety_json`。
4. 计算逐篇 `content_hash` 与整包 `manifest_hash`。
5. 与同 source 最新 release 对比，输出 `added / removed / changed / unchanged`。
6. 使用 `IPX_MIGRATION_DATABASE_URL` 或 `--dsn`；禁止使用应用连接。
7. 支持 `--dry-run`、`--allow-partial`；默认单事务，失败回滚。
8. 同一 manifest 重复导入返回 `unchanged`，不新增 release。

**验收**

- 同一快照连续导入两次：第一次创建，第二次 `unchanged`。
- 修改一篇指南后导入：新增 release，`changed=1`，旧 release 仍可读。
- `guides/` 为空或数量差异超过 5% 时默认失败，`--allow-partial` 才能继续。
- 脚本不执行任何网络请求。

## [ ] 任务 5：实现 guidance 服务层

**文件**

- 新增 `services/guidance/__init__.py`
- 新增 `services/guidance/models.py`
- 新增 `services/guidance/corpus.py`
- 新增 `services/guidance/search.py`
- 新增 `services/guidance/trigger.py`
- 新增 `services/guidance/synonyms.py`
- 新增 `services/guidance/render.py`
- 新增 `tests/unit/test_guidance_trigger.py`
- 新增 `tests/unit/test_guidance_search.py`

**改动**

1. `models.py`：`Guide`、`GuideMatch`、`TriggerDecision`、`TaskHint`、`GuidanceFinding`、`GuidanceReport`。
2. `corpus.py`：加载 release、加载指南、按 `release_id` 做进程内缓存、解析租户设置、选择有效 release。
3. `synonyms.py`：中文 → 英文技术词映射，供触发与检索共用。
4. `search.py`：
   - 查询扩展（分词 + 同义词）；
   - 按规格 §6.3 评分；
   - `MIN_SCORE=3`、稳定排序、`limit`、`environment` 调整；
   - 返回 snippet（≤320 字符）与命中词，不返回全文。
5. `trigger.py`：按规格 §7.1 的信号与阈值实现纯函数；输出可解释的 `reasons`。
6. `render.py`：把指南渲染成上下文段落，包含固定声明、来源、release、slug、hash；单篇截断 1800 字符。
7. 所有模块不直接读环境变量以外的全局状态；不发起网络请求。

**验收**

- 中文问题「实现一个确认弹窗」经扩展后能命中包含 `dialog` 的测试 fixture。
- 后端问题「解释 PostgreSQL 索引」触发分数低于阈值。
- 同一 query 两次检索结果顺序完全一致。
- 超长指南截断后 `truncated=true` 且保留来源。
- 单元测试不依赖数据库（fixture 用内存 `Guide` 列表）。

## [ ] 任务 6：接入 ContextBundle

**文件**

- 修改 `services/context_engine/bundle.py`
- 修改 `services/api/routers/agent.py`（仅事件记录）
- 修改 `tests/test_context_bundle.py`
- 新增 `tests/test_web_guidance.py`

**改动**

1. `SECTION_ORDER` 末尾增加 `"guidance"`；`SECTION_TITLES` 增加中文标题；`SECTION_BUDGET` 增加 5000；启用时读取租户 `budget_chars` 覆盖 `limits["guidance"]`（夹在 1000–12000）。
2. `ContextBundle` 增加默认空的 `errors` 与 `trace` 映射；`to_dict()` 输出两者。
3. `build_context` 增加关键字参数 `task_hint: TaskHint | None = None`，现有调用点不受影响。
4. 新增 `_guidance_items(...)`：
   - 进程开关 `IPX_GUIDANCE_ENABLED` 默认 false；
   - 租户设置缺失或关闭 → 空；
   - 无 release / 未触发 / 无命中 → 空并写 trace；
   - 命中 → 生成 `ContextItem(section="guidance", ...)`。
5. `render` 对 `guidance` 使用多行格式（标题、正文、来源），不套用 `- text（来源：...）` 的单行格式。
6. 指南读取异常捕获后写入 `bundle.errors["guidance"]`，不抛出；代码注释说明「咨询性来源」的例外理由。
7. `agent.py` 在 `build_context` 之后读取 `bundle.trace["guidance"]`，写入 `guidance.trigger` / `guidance.search` run 事件；事件不包含正文。

**验收**

- 前端问题：`items` 中出现 1–3 条 `section="guidance"`，总量 ≤ 5000 字符。
- 后端问题：无 `guidance` 条目，trace 记录 `not_triggered`。
- 关闭开关：无条目、无异常。
- 模拟语料查询异常：run 继续，`errors["guidance"]` 有值。
- `tests/test_context_bundle.py` 原有断言不变。

## [ ] 任务 7：新增 HTTP 路由

**文件**

- 新增 `services/api/routers/guidance.py`
- 修改 `services/api/routers/__init__.py`
- 修改 `services/api/routers/models.py`
- 新增 `tests/test_web_guidance_api.py`

**改动**

1. 在 `models.py` 增加：
   - `GuidanceSearchRequest`：`query` 1–500、`technologies` ≤10、`environment` 枚举、`paths` ≤20、`limit` 1–10；
   - `GuidanceSettingsUpdate`：`enabled`、`pinned_release_id`、`search_limit`、`budget_chars`；
   - `GuidanceScanRequest`：`files` 1–10、单文件 200KB。
2. `guidance.py` 实现：
   - `GET /api/guidance/status`（已登录）
   - `GET /api/guidance/releases`（管理员）
   - `GET/PATCH /api/guidance/settings`（管理员）
   - `POST /api/guidance/search`（已登录）
   - `GET /api/guidance/guides/{slug}`（已登录）
3. `PATCH settings` 写 `guidance_tenant_settings` 并记审计；固定 release 必须存在且 `status` 为 `published/deprecated`。
4. 把 `guidance.router` 加入 `services/api/routers/__init__.py::ROUTERS`，位置放在 `skills.router` 之后。
5. 错误语义按规格 §4.7；关闭状态返回 200 + 空结果，不用 4xx。

**验收**

- 未登录返回 401；非管理员访问 settings/releases 返回 403。
- 搜索响应包含 `release_id`、`queried_terms`、`matches`、`excluded`、`elapsed_ms`。
- 指南详情支持 `max_chars` 截断并返回 `truncated / omitted_chars`。
- 固定不存在的 release 返回 404。
- 路由注册后 OpenAPI 可见。

## [ ] 任务 8：P0 测试与验收

**文件**

- 新增 `tests/test_web_guidance.py`
- 新增 `tests/test_web_guidance_api.py`
- 新增 `tests/test_web_guidance_import.py`
- 新增 `tests/unit/test_guidance_trigger.py`
- 新增 `tests/unit/test_guidance_search.py`
- 新增 `tests/unit/test_guidance_render.py`

**改动**

1. 覆盖规格 §14 的测试点：分词、扩展、评分、触发、预算、截断、导入幂等、错误语义。
2. 增加预算断言：构造 10 篇超长 fixture，断言注入总量 ≤ `budget_chars`。
3. 增加安全断言：代码块外 `<script>` 被剥离；代码块内内容保留。
4. 增加离线断言：测试中 monkeypatch `socket` 或 HTTP 客户端，确认无外部请求。

**验收**

```bash
python -m pytest tests/test_web_guidance.py tests/test_web_guidance_api.py tests/test_web_guidance_import.py -q
python -m pytest tests/unit/test_guidance_trigger.py tests/unit/test_guidance_search.py tests/unit/test_guidance_render.py -q
python -m pytest tests/test_skills.py tests/test_context_bundle.py -q
```

全部通过，且不改变既有技能与上下文行为。

## [ ] 任务 9：P1 内置工具与迁移 V071

**文件**

- 新增 `services/guidance/tools.py`
- 新增 `deployments/postgres/migrations/V071__web_guidance_tools.sql`
- 同步新增 `services/identity-java/src/main/resources/db/migration/V071__web_guidance_tools.sql`
- 修改 `services/api/database.py::seed_agent_platform`
- 修改 `services/api/routers/agent.py`
- 新增 `tests/test_web_guidance_tools.py`

**改动**

1. 种入三个工具定义：`web_guidance_search`、`web_guidance_retrieve`、`web_guidance_verify`，`transport='builtin'`、`risk_level='LOW'`。
2. 不默认绑定任何 Agent；管理员按需绑定。
3. `agent.py` 增加 `WEB_GUIDANCE_TOOL_NAMES`，在 `builtin_handler` 中最先分发到 `services/guidance/tools.py::run_tool`。
4. `tools.py` 实现参数校验、retrieve 次数限制（单 run ≤3）、文件数量/大小限制、结构化错误。
5. 工具返回带 `release_id / slug / content_hash`，便于审计。
6. 每次调用写 `guidance.retrieve` run 事件（正文不写入）。

**验收**

- 绑定后可检索与取全文；未绑定时上下文预取仍工作。
- 第 4 次 retrieve 返回结构化错误，不抛异常。
- 工具定义与 `seed_agent_platform` 一致。
- 现有 `WEB_TOOL_NAMES` 行为不变。

## [ ] 任务 10：P1 评测规则与 Scan 接口

**文件**

- 新增 `services/guidance/checks.py`
- 新增 `services/guidance/rules/__init__.py`
- 新增 `services/guidance/rules/legacy.py`
- 新增 `services/guidance/rules/a11y.py`
- 新增 `services/guidance/rules/security.py`
- 新增 `services/guidance/rules/mapping.py`
- 新增 `services/guidance/compat.json`
- 修改 `services/api/routers/guidance.py`
- 新增 `tests/unit/test_guidance_rules.py`
- 新增 `tests/test_web_guidance_scan.py`

**改动**

1. `Rule` 数据类与注册表，规则带 `guide_slug`、文件 glob、正则、severity、fix_hint。
2. 实现 P1 规则：手写弹窗、旧 tooltip、可点击 div、缺 label、缺 reduced-motion、dangerous HTML、`target=_blank` 无 `rel`。
3. `checks.py::verify(files, environment)`：按扩展名过滤、行号计算、单规则去重、最多 100 条发现、固定返回 `limits`。
4. `POST /api/guidance/scan` 接入 `verify`。
5. `compat.json` 只收录主动注入的指南，字段为 `slug / environments / note`；未知 slug 不声明兼容性。
6. `environment=tauri-*` 时报告附兼容性提示，不硬排除指南。
7. 运行结束后对回答代码块做一次检查的钩子放在 `agent.py` 的回答持久化之后；仅当 trace 触发过指南时执行，失败只记 `guidance.error`。

**验收**

- 植入样例：手写遮罩弹窗、`<div onclick>`、无 label 输入框、`dangerouslySetInnerHTML`、`target="_blank"` 均命中对应规则。
- 原生 `<dialog>` 实现不被 `legacy.custom-modal` 误报。
- 超过 100 条发现时截断并标记。
- 报告始终包含 `limits`，不出现「审计通过」类结论。

## [ ] 任务 11：P1 桌面管理面

**文件**

- 新增 `desktop/src/views/web-guidance.ts`
- 修改 `desktop/src/router.ts`
- 修改 `desktop/index.html`
- 修改 `desktop/src/main.ts`
- 修改 `desktop/src/modes.ts`
- 修改 `desktop/src/workspace/layout/presets.ts`
- 修改 `desktop/src/types.ts`
- 修改 `desktop/src/api.ts`
- 修改 `desktop/src/herdr.css`

**改动**

1. 按现有视图注册方式增加 `web-guidance`：
   - `ViewName` 与 `APP_SLUGS`；
   - `index.html` 增加 `<section class="view" data-panel="web-guidance">`；
   - `PANEL`、`panelHtml()`、`navigate()`、`refreshCurrentView()`、`tabMeta()`、`TAB_FALLBACK_LABELS`；
   - `modes.ts` 增加导航项与图标；`presets.ts` 在 Control 预设中加入该视图。
2. `web-guidance.ts` 渲染：状态卡、release 列表、固定/取消固定、租户开关、预算与篇数、检索预览、正文预览。
3. 指南正文使用 marked + DOMPurify；禁止直接 `innerHTML`。
4. `types.ts` / `api.ts` 增加规格 §12.2 的类型与方法。
5. Agent 运行详情增加「规范检查」卡，读取 `guidance.verify` 事件；无事件时不显示。
6. 样式沿用现有 admin 面板与 1100px 响应式规则，不新增设计系统。

**验收**

- 深链 `#/app/web-guidance` 可进入；扩展中心可见入口。
- 开关、固定 release、检索预览均可用；错误有提示。
- 非管理员不显示写操作（后端仍兜底 403）。
- `npm run typecheck` 与 `npm run build` 通过。

## [ ] 任务 12：P2 性能、指标与版本治理

**文件**

- 新增 `services/guidance/rules/perf.py`
- 修改 `services/guidance/checks.py`
- 修改 `desktop/src/views/web-guidance.ts`
- 可选新增 `docs/specs/ipx-web-engineering-skill/metrics.md`（仅在实现指标报表时）

**改动**

1. 性能规则：图片缺尺寸、非首屏缺 lazy、LCP 候选缺 fetchpriority、渲染阻塞脚本；全部标为 advisory。
2. 指标查询：按 `run_events.payload` 聚合触发率、命中率、注入字符、截断率、Top 规则；不新增事件表。
3. 管理面增加 release 差异视图与租户固定/回滚操作；回滚只改 `pinned_release_id`。
4. 评估租户本地注解（追加而非修改上游正文），默认不实现，除非有明确需求。
5. 语料超过约 5000 篇时再评估 PostgreSQL FTS 或向量重排；当前不引入新依赖。

**验收**

- 性能规则只产生 advisory，不影响 run 状态。
- 指标 SQL 在现有 `run_events` 上可执行，不要求新迁移。
- 回滚后检索立即使用固定 release，历史事件仍可追溯到原 release。
