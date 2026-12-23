# IPX Desktop 2.0 — P1 Design System

日期：2026-12-15。状态：**进行中，已完成主题域、对比度、旧 root 覆盖收敛、legacy alias 退休与组件级第一轮（compact heights / on-brand）；完整组件 token、density 与逐页验收待续**。方案见 [IPX Desktop 2.0 — Unified AI Workspace](ipx-desktop-2.0-plan.md)，前置工程审计见 [P0 基线与深审计](ipx-desktop-2.0-p0-baseline.md)。

## 1. 为什么先修主题域

修复前，桌面主题实际分成两套：

- `tokens.css`、`style-01-base.css`、`style-15-task-workbench.css` 在 `:root` 上写共享/旧色板；
- `herdr-19-ipx-refresh.css` 的 Aurora Blue 只在 `.window`（以及重复的一份 `.login-screen`）里覆盖。

`Dialog`、`Drawer`、`Popover` 用 `createPortal(..., document.body)` 渲染，在 `.window` 之外。因此同一屏的主界面拿 Aurora palette，弹层却继承 `:root` 的旧 graphite palette。只改某个按钮或某个弹层解决不了这个层级错位。

2026-12-15 修复前的真实 Chrome 计算值：`.window` 的 light `--ipx-brand` 是 `#2786e8`，`:root` 是 `#2f76cf`；dark 分别是 `#71b3ff` 和 `#5b9bea`。27 个比较的桌面 token 中，light 只有 6 个、dark 只有 5 个在 `:root` 与 `.window` 完全一致。

## 2. 本轮改动

文件：`desktop/src/herdr-19-ipx-refresh.css`（仅 CSS；未改共享 token 源或页面业务代码）。第二轮的旧 root 覆盖收敛见第 4 节。

1. 把 light palette 从 `.window { ... }` 提到 `:root, :root[data-theme="light"] { ... }`，把 dark palette 从 `:root[data-theme="dark"] .window { ... }` 提到 `:root[data-theme="dark"] { ... }`。
2. 删除与之重复的 `.login-screen` 与 `:root[data-theme="dark"] .login-screen` token 块；登录页现在从同一个 root 主题继承。
3. 保留 `.window { background: var(--ipx-bg); }`，避免把原本由 `.window` 承担的 canvas 背景丢掉。
4. 调整无法满足 WCAG 2.x 对比度的 Aurora token：

| Token | light 修改前 → 后 | dark 修改前 → 后 |
|---|---|---|
| `--ipx-muted` | `#71839a` → `#5a6c83` | 不变 `#91a8c2` |
| `--ipx-muted-2` | `#94a4b8` → `#5f7289` | `#7089a5` → `#7a93af` |
| `--ipx-brand` | `#2786e8` → `#1a6cc7` | 不变 `#71b3ff` |
| `--ipx-brand-hover` | `#1c73d0` → `#155eb0` | 不变 `#91c4ff` |
| `--ipx-brand-active` | `#185da9` → `#124f96` | 不变 `#b3d8ff` |
| `--ipx-line-strong` | `#cbd8e7` → `#758ca7` | `#405a77` → `#5880a8` |
| `--ipx-on-brand` | 保持 `#ffffff` | 新增 `#061c33`（浅色 brand 使用白色文字） |

上表“修改前”的 light 是 `.window` 的 Aurora 值（修复前根节点实际上还是旧 graphite 值）；这张表的先后对比用于说明替换的调色曲线。源文件中的实际 diff 包含前面的 token 域提升和删除重复块。

## 3. 计算值与对比度结果

- 修复后在 `theme-after-scope.json` 的 27 个比较桌面 token 中，light/dark 都是 `:root` 与 `.window` 27/27 一致；完成最终对比度调色后再用 29 项复验，light/dark 仍为 29/29（`theme-parity-after.json`）。`:root` 的 `--ipx-brand` 与 portal 能继承到的 body 值一致。
- 对比度检查覆盖 **90 个 token 对**：ink/muted × bg/surface/surface-2；brand × 3 surfaces/brand-soft；on-brand × 3 brand 背景；ok/warn/danger/info × 自己的 soft/surface/bg；line-strong × 3 surfaces。半透明 soft 背景先与对应 surface 合成再算，不把 alpha 直接当背景。
- **修复前：70 / 90 通过，20 失败；修复后：90 / 90 通过，0 失败。**
- 代表性结果（light / dark）：brand 对 surface `5.23 / 7.31`，on-brand 对 brand `5.23 / 7.85`，muted-2 对 bg `4.59 / 5.52`，line-strong 对 surface `3.46 / 3.86`。完整逐对结果和失败项在 `contrast-before.json` / `contrast-after.json`。
- 这是 **token 级**的对比度审计，不替代真实组件的背景、透明度、hover、disabled、图像上的文字等逐页验证，也不把“90/90”说成 WCAG 全界面合规。

## 4. 收敛旧 `:root` 覆盖（第二轮）

主题域和调色修好后，旧变量块仍然在后面被加载、只是被最终的 `herdr-19` 覆盖：`style-01-base.css` 的 `:root` / `:root[data-theme="dark"]` 和 `style-15-task-workbench.css` 的 `:root[data-theme="light"]` / `[data-theme="dark"]` 还写着两套 graphite palette、旧 focus/selected 和旧尺寸。只要 import 顺序变化，界面就会翻回旧主题；静态审计里也有 51 个 custom property 被多处定义。

本轮做了：

- 删除 `style-01-base.css` 的旧桌面 palette 块（含旧 metrics、font override、data 色覆盖）和 `style-15-task-workbench.css` 的整套 Pegasus graphite token 块；共享语义色不再被桌面样式重复定义。
- 把不属于 palette 的桌面常量（Inter/JetBrains Mono、`--ipx-fs-*` alias、control heights、inspector 宽度）移入最终层的 light root 块；desktop `--ipx-data-1..4` 回到共享 token 的浅/深值。
- 在 `herdr-19` 的两个 root 块里成对定义 `--ipx-focus`、`--ipx-selected`、`--ipx-rail`、`--ipx-sidebar`：focus ring 从半透明旧蓝改成 `--ipx-surface` 2px halo + 实心新 brand 环（light brand 对 surface 5.23:1，dark 7.31:1，均 ≥3:1）；selected 使用新 brand 的透明度；rail/sidebar 使用新的 Aurora 中性层。`docs/design/COLOR_TOKENS.md` 的覆盖归属从已经失效的 `style.css` 改成最终层 `herdr-19-ipx-refresh.css`。
- **验证**：`theme-after-convergence.json` 显示 93 个 `--ipx-*` computed token 仍在；final light/dark root/window 一致性 29/29；对比度仍 **90/90**；CSS 审计：24,769→24,611 行，3,939→3,934 rules，13,780→13,676 declarations，303→302 个 duplicate selector key（713→708 处），多处定义 custom property 51→47，`!important` 仍 17（下一轮再收）；只读审计输出 `code-health-after-convergence.json`。Vitest **72 files / 487 passed**（5.10s），typecheck、build（15.22s）通过。对比度快照是在最终层改完后重新由真 Chrome computed style 抓的，不是手写值。

## 5. 退休 legacy alias（第三轮）

第二轮删掉旧 palette 覆盖后，`style-01-base.css` 顶部的 45 个 `:root` legacy alias 还在；它们把 `--brand`、`--ink`、`--muted`、`--line`、`--surface`、`--panel`、`--ok` 等旧名称映射到 `--ipx-*`。这与“不要造一套新 Token 名然后各处照旧用 alias”的目标相反，也让审计误以为旧 token 仍是正式 API。

- 逐项映射 36 个有引用的旧名到规范 token，并对桌面 `*.css` / `*.ts` / `*.tsx` 做精确替换：共 **758 处引用（20 个文件 + base 内 29 处）**；`--radius`→`--ipx-radius-lg`（同为 10px）、`--radius-sm`→`--ipx-radius-md`（同为 8px）保持数值；`--shadow-xs`→`--ipx-shadow-xs`，命令面板的旧两层 `--shadow-lg` 改为 `--ipx-shadow-overlay` 并去掉重复的 90px 黑色阴影。其余 9 个未使用 alias（如 `--violet`/`--cyan`/`--brand-ring`）直接移除，`style-01-base.css` 的整个 legacy `:root` 块删除，其余 base 规则保留。
- 在 `desktop/src/app/style-guard.test.ts` 新增护栏：平台 CSS 与页面源码不得再引用这些旧别名（`(?![-\w])` 边界避免误伤 `--line-soft` 回退）；测试数 487→488。
- **验证**：`theme-after-token-migration.json` 与 `theme-after-convergence.json` 的 93 个 computed token 逐项比较 light/dark 均无差异；1440×900 截图逐像素比较两主题均无差异（ImageChops bbox None）；`contrast-after-token-migration.json` 仍 90/90；style guard 13/13，Vitest **72 files / 488 tests passed**（4.84s），typecheck 与 build（13.54s）通过。CSS 审计：24,611→24,564 行，3,934→3,933 rules，13,676→13,631 declarations，custom prop 定义 149→104，multiply-defined 仍 47，`!important` 17；证据 `code-health-after-token-migration.json`、`legacy-token-migration.json`、`theme-after-token-migration-{light,dark}-1440x900.png`。

**仍未完成**：还有 104 个 custom property 定义、47 个多重定义（含 `--ipx-*` 与 `--acc-*` 组件局部值）、17 个 `!important`、hard-coded 旧颜色字面量；组件 token/状态契约、密度、逐页七项验收都未做。不要把本轮“alias 退休”说成 Design System 已完成。

## 6. 复验命令与证据

```bash
# Chrome 读取真实 computed token，切 light/dark（本地 Vite 1420 + API 18000）
python3 scripts/audit_design_contrast.py \
  --snapshot build/desktop/qa/desktop-2.0/p1/theme-after-contrast.json \
  --out build/desktop/qa/desktop-2.0/p1/contrast-after.json

cd desktop && npm run -s typecheck && npm run -s test && npm run -s build
```

本轮结果：对比度 90/90（退出码 0）；desktop typecheck 通过；Vitest **72 files / 487 tests passed**（5.04s）；`vite build` 成功（12.83s，仍有既有的大 chunk 警告）。

收敛后复验：`node desktop/scripts/audit-desktop-2.0.mjs --out build/desktop/qa/desktop-2.0/p1/code-health-after-convergence.json`；`python3 scripts/audit_design_contrast.py --snapshot .../theme-after-convergence.json --out .../contrast-after-convergence.json` → 90/90。Vitest 72 files / 487 passed（5.10s）；typecheck、build（15.22s）通过。

证据目录：`build/desktop/qa/desktop-2.0/p1/`。

- `verification-summary.json`（本轮状态、修改前后数、检查项与全部证据文件 sha256）
- `theme-before.json`、`theme-before-contrast.json`、`contrast-before.json`（修复前；brief snapshot 只录了 27 个桌面 token，其余未改动的共享语义 token 用同版本 `tokens.css` 的值补齐后对比）
- `theme-after-scope.json`、`theme-after-scope-{light,dark}-1440x900.png`（只做主题域提升后）
- `theme-after-contrast.json`、`theme-after-contrast-{light,dark}-1440x900.png`（第一轮调色后）
- `theme-parity-after.json`（最终调色后 root/window 29 项一致性的补验）
- `contrast-after.json`、`desktop-build.log`、`vitest.log`
- `theme-after-convergence.json`、`theme-after-convergence-{light,dark}-1440x900.png`、`contrast-after-convergence.json`、`code-health-after-convergence.json`
- `vitest-convergence.log`、`desktop-build-convergence.log`、`typecheck-convergence.log`
- `legacy-token-migration.json`（36 个旧名 → canonical 映射、758 处替换、逐文件计数）、`style-guard-legacy-migration.log`、`theme-after-token-migration.json`、`theme-after-token-migration-{light,dark}-1440x900.png`、`theme-after-token-migration.cjs`、`contrast-after-token-migration.{json,log}`、`code-health-after-token-migration.json`、`vitest-token-migration.log`、`desktop-build-token-migration.log`、`typecheck-token-migration.log`
- `component-control-heights.json` / `.log`（真实浏览器 computed 控件尺寸）、`check-button-control-heights.mjs`、`component-contrast-after.json`、`typecheck-component-contract.log`、`vitest-component-contract.log`、`desktop-build-component-contract.log`（第四轮组件级结果）

对比度脚本见 [scripts/audit_design_contrast.py](../../scripts/audit_design_contrast.py)；它是只读检查，不修改源代码。

## 7. 组件级第一步：控制高度与 on-brand（第四轮）

前三轮把 token 的来源和主题域收敛后，这一轮开始检查组件级状态契约，首先测控件的真实计算样式（Playwright + 本地 Vite 1420 + API 18000，1440×900，light/dark）。

- 发现 `herdr-19-ipx-refresh.css` 的 `.btn { min-height: 32px; }` 与 `style-02-shell-dashboard.css` 的 `.btn.sm { height: 28px; }` 冲突：`height` 有值但 `min-height` 仍由更晚的 `.btn` 规则接管，所有 compact 按钮实测 **32px** 而不是 28px。68 处 `btn sm` 使用受影响；`.btn.sm.ui-btn-icon` 是 28px 宽 × 32px 高，不是正方形。
- 同时 `.btn.sm`（specificity 0,2）覆盖了 `herdr-18-ui-kit.css` 的 `.ui-btn-icon { padding: 0 }`（0,1），造成图标按钮仍带 8px 左右内边距。另 `.send` 的 icon 颜色来自 `--ipx-surface`，没有跟随 `--ipx-on-brand`（dark theme 的 on-brand 是 `#061c33`）。
- 改动只在 `desktop/src/herdr-19-ipx-refresh.css`：给 `.btn.sm` 同时设置 `height` 与 `min-height: var(--ipx-control-h-xs)`；以更高 specificity 的 `.btn.sm.ui-btn-icon { padding: 0 }` 恢复图标按钮原有意图；`.btn.lg` 补 `min-height: var(--ipx-control-h-lg)`；`.send { color: var(--ipx-on-brand) }` 对齐品牌背景上的语义文字色。没有改页面业务代码或后端。
- **真实 computed 验证（两个主题一致）**：默认 `.btn` 32px，`.btn.sm` **28px**，`.btn.sm.ui-btn-icon` **28×28** 且 padding 0，`.btn.lg` 38px，`.btn.wide` 34px，`.ui-input` 34px。`component-control-heights.json` 记录逐控件颜色/背景/高度；`component-contrast-after.json` 的 18 个 enabled 组件文字/背景对均 ≥4.5:1（最小 5.00，light ghost；disabled 用 opacity，按 WCAG disabled 豁免且不计入）。这不是全界面合规结论。
- `style-guard.test.ts` 新增“紧凑按钮 28px 不被基础 min-height 撑大”断言（第三轮 488，本轮 +1 到 489）。typecheck、Vitest **72 files / 489 tests**（4.68s）、build（13.46s，仍大 chunk 警告）均通过。

**边界**：这是组件级第一刀，不是完整的状态/密度契约。disabled 的 opacity、hover/active 的更细状态、`--acc-*` 局部变量与 hard-coded 颜色仍未系统收敛；也还没有做逐页七项验收。

## 8. 还没有做（P1 继续）

- legacy palette/alias 已退休；仍待收敛的是 47 个多重定义 custom property（尤其 `--acc-*` 组件局部值 vs 最终层）、hard-coded 旧颜色字面量与组件 token 的三层命名/归属。
- 组件的 compact 高度、on-brand 与图标按钮 padding 已在第一轮对齐；组件状态（hover/active/destructive/disabled）、密度、focus ring、typography scale 的正式契约仍不完整，`herdr-19` 还是过渡样式层。
- 也还没有逐页七项验收（PageHead、操作栏、Loading/Empty/Error/Success、键盘可达、真实 API 权限、响应式、两种主题）；这部分需要 P1 后续和 P2/P3 联动。
- 本轮未改 backend，也未改变权限或安全边界。
