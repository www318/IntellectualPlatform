# IPX Desktop 2.0 — P0 深审计：依赖、CSS、路由与权限

日期：2026-12-15。阶段：**P0 / 阶段 0 工程审计（补充）**。上层基线与边界见
[P0 工程验收基线](ipx-desktop-2.0-p0-baseline.md)，产品方案见
[IPX Desktop 2.0 — Unified AI Workspace](ipx-desktop-2.0-plan.md)。

**结论：P0 要求的代码级审计已可重复执行；仍不能把 P0 宣布为完整通过，因为 GitHub Actions 受账户计费阻塞，13 个 job 没有执行任何步骤。**

## 1. 复现方式

```bash
# 仓库根目录运行；只读源码，只写 build/ 下的证据 JSON
node desktop/scripts/audit-desktop-2.0.mjs
python3 scripts/audit_desktop_permissions.py
```

- 依赖图 + 页面覆盖 + CSS：`desktop/scripts/audit-desktop-2.0.mjs`
  → `build/desktop/qa/desktop-2.0/p0/code-health.json`
- FastAPI 路由分类：`scripts/audit_desktop_permissions.py`
  → `build/desktop/qa/desktop-2.0/p0/api-permissions.json`
- `build/` 按仓库惯例不作为 Git 交付；脚本、文档和判定在 Git 中。

## 2. 组件依赖图（212 个本地模块）

范围：`desktop/src/**/*.{ts,tsx}` 与 `packages/ui-contract/src/**/*.{ts,tsx}`，排除
`*.test.*` / `*.spec.*`。共 **212 个模块、63,050 行、859 条本地 import 边、0 个 import 环**。
`desktop/src/app/pages/` 有 117 个模块（含 hooks/helpers）41,219 行；`dispatch.ts` 的
`PAGE_REGISTRY` 有 **59 个 view → 59 个 primary page 文件**。

| 指标 | 结果 |
|---|---:|
| 直接 import 共享 UI Kit（`desktop/src/app/ui/index.ts`）的 primary page | 58 / 59 |
| 传递可达 UI Kit 的 primary page | 59 / 59 |
| 可达至少一个文件名含 `api` 的模块的 primary page | 54 / 59 |
| page 目录含原生 `<button>` 的文件 | 57 个文件，共 382 个标签 |

- 不是“没有用 UI Kit”：59/59 经传递可达 UI Kit。真正的问题是大量页面仍有自己的按钮/布局实现，
  说明 UI Kit 的覆盖是“可达”而非“全部替代”。382 个 `<button>` 是 P1 迁移队列的输入，不等于 382 个缺陷。
- 54/59 是**文件名启发式**，不等于 5 个页面“没有任何 API”。未命中：`agent-internals`、
  `more`、`memory-internals`、`experiments`、`a2a`；其中可能使用能力查询/helper 或确实是规划中页面。
  在改动这些页的 API 连接前必须逐个人工确认。
- 高 fan-in（被很多模块依赖）：`app/ui/index.ts` 79、`src/ui.ts` 75、`src/types.ts` 65、
  `app/api.ts` 62、`app/router.ts` 46、`src/workspace.ts` 29。
- 高 fan-out（依赖很多模块）：`app/dispatch.ts` 60、`app/ui/index.ts` 18、
  `RunDetailPage.tsx` 14、`workspace/panels.tsx` 14、`AgentCommandCenterPage.tsx` 13。
- 结论：没有必须“先拆”的循环依赖；优先收敛 UI Kit 边界与少数超大页，而不是再造一个平行组件库。

## 3. CSS 债务（42 文件 / 24,769 行）

PostCSS 解析全部顶层 CSS；口径是“相同条件上下文 + 完全相同的 selector 文本”。

| 指标 | 结果 |
|---|---:|
| 规则 / 声明 | 3,939 / 13,780 |
| 唯一 selector 键 | 3,529 |
| 重复 selector 键 | 303（合共 713 处） |
| `!important` | 17（9 个文件） |
| `@media` / `@layer` / `@supports` / `@keyframes` | 56 / 0 / 0 / 14 |
| 自定义属性定义 | 149 种；51 种在多个文件/位置重复定义 |

- `.statusbar` 8 次、`.titlebar` 7 次、`.main` 6 次、`.panel-head`/`.titlebar-title`/`.window` 等 5 次；
  这说明旧样式仍被多个 history layer 覆盖，属于需要一条条归一化的样式来源，而非可以直接删的重复。
- `!important` 主要集中在 `herdr-19-ipx-refresh.css` 4、`style-10-app-shell.css` 3、`herdr-02-dock.css` 2、
  `herdr-08-ide.css` 2、`style-11-admin.css` 2。
- 自定义属性重复含 light/dark/作用域覆盖，不能按“重复定义 = 冲突”处理；P1 要按语义 token
  （颜色、间距、圆角、阴影、动效）收敛并在同一上下文中验证。
- CSS 入口已确认：`main.tsx` 顺序加载 tokens → style → herdr → enterprise → first-session →
  change-review → context-workspace → admin-workspace → herdr-19 → mount；`style.css` 聚合 style-01…15，
  `herdr.css` 聚合 herdr-01…18。P1 不得改导入顺序“碰运气”，必须显式定义层级。
- 2026-12-15 P0 的 53 状态 Chromium 验证仍是 selector 可解析证据（invalid 0），**不等于**每条规则
  在所有主题/状态正确；P1 另做计算样式与截图对照。

## 4. API 与权限映射（静态路由分类）

`services/api/routers/*.py` 的 FastAPI 装饰器（HTTP 方法）共 **504 个 handler（497 个唯一
path+method）**；`contracts/openapi/ipx-api-v1.json` 有 415 paths / 507 operations。504 个 handler
的 path+method 全部命中 OpenAPI；OpenAPI 额外 10 个 operation 是 app 顶层/健康检查/别名等，
不在本脚本的路由文件范围。OpenAPI 没有 tags/security 元数据，所以权限不能从 OpenAPI 推断。

| 分类（静态优先级：admin > user > device > internal_hmac > public） | handler 数 |
|---|---:|
| `Depends(current_user)` + 明确 `require_admin`/`is_admin` 守卫 | 220 |
| `Depends(current_user)`，普通用户（租户/角色由 handler 内查询） | 275 |
| `Depends(device_identity)` 设备通道 | 1 |
| 内部 HMAC（`internal_auth`/`_signed_context` 等 helper，非用户 JWT） | 3 |
| 无用户/设备/内部 HMAC 依赖（登录、注册、refresh、配对码、OAuth callback） | 5 |

- `current_user` 从 Bearer token 验证 HS256 签名并取 `tenant`；密码错误/无 token 不会进入业务 handler。
- `require_admin` 按当前租户的 `user_roles` join `roles.name='admin'` 检查，拒绝时记
  `admin_access_denied` 并返回 403，不是仅靠 UI 隐藏按钮。
- `public` 的 5 个是身份/会话建立入口；`/api/oauth/callback` 是外部回跳，内部 HMAC 路由另有
  nonce/租户绑定校验。**该分类是静态依赖扫描，不是渗透测试；handler 内部是否还检查资源归属、
  租户/用户作用域，需在 P2–P4 修改对应页面时逐项验证。**
- 权限对 UI 的含义：管理页（如知识图谱、Skills、MCP、策略、审计、成员/计费）不能仅因
  `availability=available` 就假定任何用户都有权限；普通用户应走 403/空态解释，不用全局
  “可用/规划中”两态。

## 5. 已确认的技术债优先级（输入 P1–P4）

| 优先级 | 债务 | 归属 |
|---|---|---|
| P0 | Actions 计费 blocker 未解除，13 job failed 无 steps | Owner / Release |
| P1 | 303 selector 键重复、17 `!important`、0 `@layer`；`herdr-19` 仍是覆盖层 | P1 Design System |
| P1 | 57 个 page 文件有 382 个 raw `<button>`；UI Kit 仅“可达”未统一 | P1 Design System |
| P1 | `modes.ts:83` “56” 注释 vs 实际 59；`availability` 二值模型 | P1/P2 |
| P1 | 59 view 中 5 个文件名未命中 api 模块，需确认实际数据来源 | P1/P2 前 |
| P2 | 页面路由 → API/权限映射尚未逐 endpoint 呈现在产品清单；本次只做全局静态分类 | P2 Command Center |
| P3/P4 | 知识图谱/管理页的异步数据、错误态、空态与权限提示未本轮全面验证 | P3/P4 |
| P5 | Tauri WebView、深色、hover/dialog、窄屏、真实键盘尚未覆盖 | P5 Release |

## 6. 边界

- 本轮仅新增只读审计脚本和文档；未修改运行时、CSS、tokens、路由、API 或权限逻辑。
- 未重跑 GitHub Actions；继续等待仓库 owner 解除计费 blocker 后在同一 head 重跑。
- 未开始 P1 的 token/组件/CSS 修改；不把“依赖图无环”“selector invalid 0”当作视觉验收通过。
