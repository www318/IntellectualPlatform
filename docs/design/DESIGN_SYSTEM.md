# IPX Design System

版本：1.0（2026-11-30）
Token 源码：`packages/design-tokens/tokens.css`
同步：`python3 scripts/sync_design_tokens.py`（`--check` 校验两端生成文件）

## 1. 权威链

```
DESIGN_PHILOSOPHY.md
  → DESIGN_SYSTEM.md（本文件）
  → COLOR_TOKENS.md / TYPOGRAPHY.md / SPACING.md / COMPONENT_RULES.md / UX_PATTERNS.md
  → WEB_GUIDELINES.md / DESKTOP_GUIDELINES.md
  → 实现
  → 截图验收 + web-design-guidelines 审查
```

冲突处理：本文件 > 平台指南 > Skill 建议。任何被否决的 Skill 建议记录在实现 PR/提交说明中，不写入代码注释。

## 2. Token 规则

- 页面与组件 CSS 只能使用 `--ipx-*`；禁止新硬编码颜色、圆角、阴影、字号。
- 允许的硬编码：`0`、`100%`、`1px` 边框、透明色；数值间距必须用 `--ipx-space-*`。
- 旧变量（`--ink`、`--brand`、`--radius` 等）在迁移期是别名，只允许减，不允许新增。
- Token 命名：`--ipx-<类别>-<语义>[-<状态>]`；不按页面命名（禁止 `--home-blue`）。

## 3. Token 清单

### 3.1 颜色

| Token | 值 | 用途 |
| --- | --- | --- |
| `--ipx-bg` | `#F5F6F8` | 应用画布 |
| `--ipx-surface` | `#FFFFFF` | 面板/卡片/浮层 |
| `--ipx-surface-2` | `#FAFBFC` | 次级表面、表头、工具栏 |
| `--ipx-line` | `#E4E7EC` | 常规边框/分隔线 |
| `--ipx-line-strong` | `#D0D5DD` | 输入框、次级按钮边框 |
| `--ipx-ink` | `#101828` | 主文本 |
| `--ipx-ink-2` | `#344054` | 次文本 |
| `--ipx-ink-3` | `#475467` | 三级文本 |
| `--ipx-muted` | `#667085` | 辅助说明 |
| `--ipx-muted-2` | `#98A2B3` | 占位符、禁用文本 |
| `--ipx-brand` | `#2563EB` | 主操作、链接、激活 |
| `--ipx-brand-hover` | `#1D4ED8` | 悬停 |
| `--ipx-brand-active` | `#1E40AF` | 按下/激活文本 |
| `--ipx-brand-soft` | `#EEF4FF` | 激活底、信息底 |
| `--ipx-brand-line` | `#C7D7FE` | 品牌浅边框 |
| `--ipx-ok` / `--ipx-ok-soft` | `#067647` / `#ECFDF3` | 成功/在线 |
| `--ipx-warn` / `--ipx-warn-soft` | `#B54708` / `#FFFAEB` | 警告/待处理 |
| `--ipx-danger` / `--ipx-danger-soft` | `#B42318` / `#FEF3F2` | 失败/高风险 |
| `--ipx-info` / `--ipx-info-soft` | `#175CD3` / `#EFF8FF` | 中性信息 |
| `--ipx-data-1..4` | `#2563EB` `#0E9384` `#B54708` `#475467` | 图表序列 |
| `--ipx-focus` | 双层焦点环 | 键盘焦点 |

禁止：violet/cyan 作为装饰强调；渐变；半透明品牌色充当文本。

### 3.2 字体

| Token | 值 |
| --- | --- |
| `--ipx-font` | `-apple-system, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif` |
| `--ipx-mono` | `ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace` |
| `--ipx-text-11/12/13/15/20/24` | 11/12/13/15/20/24px |
| `--ipx-leading-ui` | 1.4 |
| `--ipx-leading-prose` | 1.65 |

### 3.3 间距、圆角、阴影、层级

| 类别 | 值 |
| --- | --- |
| 间距 | `--ipx-space-1..10` = 4/8/12/16/20/24/32/40/48/64 |
| 圆角 | `xs 4`、`sm 6`、`md 8`、`lg 10`（仅浮层） |
| 阴影 | 仅 `--ipx-shadow-overlay: 0 12px 32px -12px rgba(16,24,40,.18)` |
| 层级 | sticky 10 / overlay 100 / toast 200 / command 300 |

禁止：静态面板阴影、12/16px 卡片圆角、卡片嵌套。

### 3.4 桌面端覆盖层（UI-01）

`desktop/src/tokens.css` 与 `web/src/styles/tokens.css` 是生成物，禁止手改。桌面端的色板、字体与新增层级放在 `desktop/src/style.css` 的覆盖块里：`:root` 与 `:root[data-theme="dark"]` 各一份，必须成对修改。

- 覆盖既有 `--ipx-*`（仅桌面端生效）：neutrals、brand、data、focus、selected、`--ipx-font`、`--ipx-mono`。
- 新增（共享源没有）：`--ipx-fs-*` 语义别名（只映射共享阶梯）、`--ipx-radius-control/card`、`--ipx-control-h/-sm/-lg`、`--ipx-header-h`、`--ipx-tabbar-h`、`--ipx-sidebar-w`、`--ipx-inspector-w/-min/-max`。
- 不可覆盖：语义色 `--ipx-ok/warn/danger/info` 及 `-soft`、字号阶梯（11/12/13/15/20/24）。规则见 `COLOR_TOKENS.md`，由 `style-guard.test.ts` 校验。
- 圆角沿用共享源取值（xs 4 / sm 6 / md 8 / lg 10），桌面端不覆盖。
- 代价：Web 与 Desktop 的品牌色与桌面中性表面不一致；语义色与字号已统一。要再统一品牌需另开一次共享令牌变更，并重跑 `python3 scripts/sync_design_tokens.py`（`--check` 必须保持通过）。

## 4. 组件契约（两端一致）

| 组件 | 高度 | 圆角 | 关键规则 |
| --- | --- | --- | --- |
| Button | 28（sm 24 / lg 32） | 6 | primary 实色；无渐变；focus 环 |
| Input/Select | 30 | 6 | focus 品牌边框 + 环；错误附说明 |
| Dialog | — | 10 | 最大 520；仅浮层阴影；焦点锁定 |
| Dropdown | 行 32 | 8 | 浮层阴影；键盘上下 |
| Tooltip | — | 6 | 深色底；不承载关键信息 |
| Tabs | 32 | 0 | 2px 底部指示条；不用胶囊底 |
| Table | 行 36 | 0 | 表头 11px；数字右对齐；无外卡片 |
| Sidebar | 条目 30 | 6 | 激活态浅底 + 左标记 |
| Command Palette | 输入 36 / 行 34 | 10 | 560 宽；全键盘 |
| StatusIndicator | 20 | 4 | 6px 点 + 11px 文本；无发光 |
| EmptyState | — | — | 15px 标题 + 12px 说明 + 一个动作 |
| Section | — | 8 | 1px 边框；内部不再套面板 |
| StatStrip | — | — | 数字 20 tabular；标签 11；最多 4 项 |

## 5. 平台差异

| 维度 | Web | Desktop |
| --- | --- | --- |
| 导航 | 侧栏 224px，<900px 抽屉 | 侧栏 216px（`--ipx-sidebar-w`），≤900px 隐藏 Inspector |
| 画布 | 最大 1280px，页面留白 24/28px | 全宽多面板，无内容最大宽度 |
| 交互重心 | 浏览、检索、表单 | 快捷键、命令面板、Inspector、终端 |
| 浮层 | Dialog / Dropdown | 增加 Command Palette 与多面板 |

## 6. 落地检查

- 页面 CSS 中新出现的硬编码颜色数量必须为 0。
- 同类组件只允许一个实现；重复实现必须合并或删除。
- 每次阶段结束运行截图脚本与两端 build。
