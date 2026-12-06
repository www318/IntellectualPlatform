# UX-30 CSS 收敛审计

- 分支：`codex/e2e-04b-desktop-orchestration`
- 基线：`f7754e8`（UX-29）
- 范围：`desktop/src` 下除生成物 `tokens.css` 与挂载胶水 `mount.css` 之外的 7 个样式文件
- 原则：只做可证明不改变计算结果的收敛；不改变页面视觉、交互与类名契约

## 1. 加载链与覆盖结构

`desktop/src/app/main.tsx` 按固定顺序引入样式：

```text
tokens.css → style.css → herdr.css → enterprise.css → first-session.css
→ change-review.css → context-workspace.css → admin-workspace.css → mount.css
```

后加载文件通过“同名选择器 + 后置声明”覆盖前序文件，形成实际生效的覆盖链。审计确认：

| 关系 | 数量 |
| --- | --- |
| 在 ≥2 个文件中重复定义的选择器（按拆分后的单一选择器计） | 175 |
| 其中 `style.css` + `herdr.css` | 136 |
| `style.css` 与 `herdr.css` 共有的完整选择器（未拆分） | 146 |
| `style.css` 独有 / `herdr.css` 独有 | 1301 / 1411 |
| 同名选择器但声明值冲突（真实覆盖） | 124 组 |

结论：`herdr.css` 不是 `style.css` 的复制，而是主题与结构覆盖层；两者各自承担大量独有规则，不能简单合并文件。

## 2. 重复与冗余量化

以 `f7754e8` 为基线，对 7 个文件做规则级和声明级比对：

| 指标 | 基线数量 |
| --- | --- |
| 完全重复规则组（选择器、媒体条件、声明值全部相同） | 33 组 / 68 处 |
| 声明级冗余（同一选择器与媒体条件下，后续规则已同值重设） | 288 条声明 / 149 条规则 |
| 精确未使用的类名（源码、测试、HTML 中均无独立出现） | 381 个 |
| 仅作为其他类名子串出现的类名（如 `composer` ⊂ `ws-chat-composer`） | 29 个 |
| 由上述未使用类名构成的规则 | 436 条 / 约 2126 行 |

死规则分布（基线粗估；Stage 2 执行时按运行时类名排除规则重新判定，实际删除数量见 3.2）：

| 文件 | 死规则 | 约行数 |
| --- | --- | --- |
| `herdr.css` | 225 | 1236 |
| `style.css` | 205 | 867 |
| `enterprise.css` | 3 | 23 |
| `first-session.css` | 3 | 少量 |
| 其余文件 | 0 | 0 |

死规则集中在两处：

- 旧版工作台类名（`win-btn`、`conv-*`、`agent-*`、`proc-chip`、`quick-*`、`chat-input` 等）已被新的 `ws-*` / `acc-*` / `ep-*` 命名替代；
- `style.css` 末尾存在多轮追加的“再加一层”规则，与文件前部的同名规则重复。

## 3. 已执行的收敛

### 3.1 Stage 1：重复规则与冗余声明

只做两类可证明等价的操作：

1. **删除完全重复规则**：同一媒体条件下选择器与声明值完全相同的规则，保留最后一次出现，删除之前的副本。CSS 级联中后置同值规则会重新断言同一结果，因此删除前置副本不改变计算值。
2. **删除同值重设的声明**：同一选择器（组合选择器要求每个成员都满足）在后续规则中已用相同属性值重设时，删除前置声明。

执行结果：

| 项目 | 数量 |
| --- | --- |
| 删除重复规则 | 45 条 |
| 删除冗余声明 | 187 条 |
| 净减少行数 | 301 行（含同步清理的连续空行） |
| 涉及文件 | `style.css`、`herdr.css`、`enterprise.css`、`first-session.css` |

校验方式：

- 使用独立解析器分别读取基线（`git show HEAD:...`）与修改后的文件，按加载顺序合并级联，逐选择器、逐属性比较最终生效值；
- 合并级联差异属性：**0**；
- `npm run typecheck`、`npx vitest run`（60 文件 / 408 用例）、`npm run build` 均通过。

本轮的删除均满足“后置同值重设”，因此不依赖任何视觉回归环境即可确认计算值不变。

### 3.2 Stage 2：死规则清理

在严格排除运行时生成类名后，删除源码中不再出现的旧版规则：

| 文件 | 删除规则 | 净减行数 |
| --- | --- | --- |
| `herdr.css` | 234 | 1778 |
| `style.css` | 163 | 940 |
| `enterprise.css` | 3 | 28 |
| `first-session.css` | 3 | 3 |
| 合计 | 403 | 2749 |

排除规则：

- 第三方运行时类名前缀：`hljs-`、`language-`、`token`、`shiki`、`prism`；
- 动态状态类：`is-`、`has-`、`js-`、`u-`、`sr-` 前缀，以及 `ok`、`warn`、`danger`、`info`、`active` 等裸状态词；
- 源码模板字符串中出现的动态前缀（如 `chat-`、`agent-`、`is-`）；
- `@container`、`@layer`、`@keyframes`、`@font-face` 区域保持原样，不参与删除。

校验方式：

- 逐文件比对删除前后的选择器集合：被删除的选择器所包含的类名均在源码中精确未出现，问题数 **0**；
- 每个批次均运行 `npm run typecheck`、`npx vitest run`（60 文件 / 408 用例）、`npm run build`，全部通过；
- `style-guard.test.ts` 的变量引用、语义色、字号阶梯检查保持通过。

## 4. 未执行的部分

### 4.1 覆盖链合并（124 组真实冲突）

同名选择器在多个文件中存在不同值，属于有意的主题与结构覆盖。合并需要逐组判断“最后一次有效声明”，并处理与更高优先级选择器的交互，风险显著高于本轮，暂不执行。

### 4.2 样式护栏

`desktop/src/app/style-guard.test.ts` 目前只校验：

- `src/app` 下仅允许 `mount.css`；
- 样式表引入白名单；
- 共享语义色与字号阶梯不被重定义；
- 变量引用已定义或带显式回退。

它不检测跨文件重复规则或死规则，因此本轮的收敛结果没有自动防回归约束。

## 5. 建议的后续阶段

| 阶段 | 状态 | 内容 | 前置条件 |
| --- | --- | --- | --- |
| Stage 2 | 已完成 | 清理 403 条死规则（约 2749 行），按 `herdr.css` / `style.css` / 其余文件三批提交 | — |
| Stage 3 | 待做 | 按 124 组冲突逐组合并覆盖层，优先处理 `window` / `titlebar` / `app-body` 等布局链 | Stage 2 完成，且布局截图可对比 |
| Stage 4 | 待做 | 在 `style-guard.test.ts` 增加“禁止新增完全重复规则”的护栏 | 明确允许的例外清单 |
| Stage 5 | 待做 | 把追加式覆盖层按职责拆分为明确的文件边界，减少“后置补丁”式写法 | 前序阶段稳定 |

## 6. 风险与回滚

- 本轮分四批提交：重复规则与冗余声明 1 批，死规则按 `herdr.css` / `style.css` / 其余文件 3 批；回滚可按提交粒度 `git revert`，不涉及数据结构或接口。
- Stage 1 的删除均满足“后续同值重设”，计算值可证明不变。
- Stage 2 依赖源码扫描判定类名未使用。若后续发现某条删除影响视觉，说明存在未识别的运行时生成类名；应按文件粒度回退对应批次，并在排除清单中补充该前缀。
- 若后续发现某条 Stage 1 删除影响视觉，说明存在未纳入模型的选择器交互；应按文件粒度回退对应提交，而不是整体回滚。

## 7. 浏览器冒烟检查（2026-12-06）

- 环境：Vite 开发服务 `http://localhost:1420` + 本地 API `http://localhost:18000`；不是真实 Tauri 窗口。
- 登录：本地临时租户 `ux30-smoke-93566442`，仅存在于开发库，不涉及生产数据。
- 结果：工作台、Agent 指挥中心、变更审查、企业总览 **4/4 PASS**；页面无空白、无致命错误覆盖层。
- 控制台：无 error / warning，仅有 `[vite] connecting...`、`[vite] connected.` 与 React DevTools 提示。
- 截图：`docs/design/ux-30/app-shell.jpg`、`agent-command-center.jpg`、`enterprise-overview.jpg`。
- 限制：新租户数据较少（组织 0、预算 0），本次覆盖布局、空状态与基础交互，未覆盖高密度真实租户数据与 Tauri 原生窗口。

### 7.1 测试数据清理

冒烟使用的临时租户 `ux30-smoke-93566442`（`tenant_id = 12166cc5-d42f-426b-9ad7-df67cc0daba2`）已在本地开发库清理：

| 检查项 | 结果 |
| --- | --- |
| 数据库删除记录 | 128 行 |
| 事务提交 | 成功 |
| 关联租户数据残留 | 0 行 |
| Tenant 记录 | 0 行 |
| User 记录 | 0 行 |
| 对象存储 | 无需清理（未上传文件） |
| 清理状态 | 已完成 |

清理覆盖 `agent_tool_bindings`、`tool_definitions`、`agent_definitions`、`users`、`roles`、`user_roles`、`refresh_sessions`、`audit_logs`、`skill_definitions`、`skill_versions`、`tenants`；删除后在所有含 `tenant_id` 的表上复核残留为 0。
