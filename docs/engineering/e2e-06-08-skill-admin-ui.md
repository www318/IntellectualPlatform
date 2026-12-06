# E2E-06-08：技能管理界面（候选 / 版本验证 / 效果观察）

> 基线：E2E-06-07（提交 `a8a0677`）。
> 本阶段只改管理界面与前端类型，不改 Schema、迁移与后端路由。
> 日期：2026-12-06。

## 1. 目标与非目标

**目标**：让 Web / Desktop 管理员能真实使用 06-05 ~ 06-07 已冻结的能力：

- 查看学习候选的来源、置信度并完成评测与发布决策；
- 查看版本静态验证结果，并能手动复验与回滚；
- 查看技能曝光后的观察指标、基线、未计数项与 Run 级追溯。

**非目标**：

- 不新增后端接口、表或迁移；
- 不把观察差值渲染成“技能提升 / 降低”的因果结论；
- 不为未实现功能保留假按钮或占位交互。

## 2. 界面改动

### Web（`web/src/components/admin/SkillsPage.tsx`）

- 技能编辑器与列表支持 `project` 作用域；
- 学习候选：置信度、来源展开、评测、批准 / 要求修改 / 拒绝、从交付事件提取；
- 版本历史：卡片展示验证状态、复验、回滚、得分与检查项；
- 效果观察：7 / 30 / 90 天切换、归因边界、基线、未计数、技能行、Run 追溯。

### Desktop（`desktop/src/app/pages/SkillsPage.tsx`）

- 同步 Web 的候选、版本与效果观察能力；
- “生成候选”由空按钮改为真实 `POST /api/learning/candidates`；
- 新增“学习候选”面板开关、来源展开、版本复验与效果观察面板；
- 编辑器与列表支持 `project` 作用域。

类型定义同步在 `desktop/src/types.ts`（`web/src/types.ts` 已于 06-07 提交）。

## 3. 复用的只读 / 写接口

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/skills/effectiveness` | 技能×版本观察摘要、基线、未计数 |
| GET | `/api/skills/effectiveness/runs` | Run 级曝光追溯 |
| GET | `/api/skills/{id}/versions/{version}` | 版本详情与最新评估 |
| POST | `/api/skills/{id}/versions/{version}/evaluate` | 手动复验 |
| GET / POST | `/api/learning/candidates` | 候选列表与手工生成 |
| POST | `/api/learning/candidates/{id}/evaluate` | 候选评测 |
| POST | `/api/learning/candidates/{id}/decision` | `publish` / `request_changes` / `rejected` |
| GET / POST | `/api/learning/candidates/{id}/sources` | 候选来源 |
| POST | `/api/learning/candidates/extract` | 从交付事件提取候选 |

界面只消费这些真实接口，没有前端本地伪造数据。

## 4. 真实 UI 验证（Playwright）

环境：数据库 `ipx_ui`（PostgreSQL 55432），API `127.0.0.1:18000`，
Web Vite `localhost:5173`，Desktop Vite `localhost:1420`。

种子数据：7 条曝光 Run（4 completed / 2 failed / 1 running）、
6 条基线 Run、1 条无快照 Run；1 个学习候选、2 条 run 来源；
技能 v1 使用占位指纹、v2 由真实保存链路生成正确指纹。

| 检查项 | 结果 |
| --- | --- |
| 效果观察：归因边界、曝光 7、终态 6、完成率 66.7% | PASS |
| 基线 6 / 50.0%，未计数：无快照 1 · 非终态 1 | PASS |
| Run 追溯：7 条，running 标为非终态 | PASS |
| 版本：v2 复验后“验证通过”，得分 1.00，`hash_integrity` 通过 | PASS |
| 候选来源：展开 2 条 run 来源，贡献 `apply→commit→ci→merge` | PASS |
| Web 构建（`tsc -b && vite build`） | PASS |
| Desktop 构建（`tsc --noEmit && vite build`） | PASS |

补充说明：v1 的占位指纹会被完整性校验判为未通过，说明复验门禁真实生效；
v2 通过真实保存链路生成指纹并通过复验。四张 Web 截图与三张 Desktop 截图
已人工核对布局、文案与归因声明，验证截图作为临时产物不纳入仓库。

## 5. 边界与未做

- 差值（如“较基线 16.7pp”）只作为描述性观察值展示，不附带因果判断；
- 样本不足时比率显示“样本不足”，不显示 0；
- 不提供自动晋升、自动下架或按效果排名的交互；
- 桌面端在同一份前端代码与 API 契约下完成浏览器内核冒烟，未启动 Tauri 原生窗口。
