# IPX Color Tokens

来源：`packages/design-tokens/tokens.css`。本文件解释用途，不重复定义数值以外的规则。

## 双端共享与平台覆盖

- **共享 Foundation（两端必须一致）**：中性色、语义色 `--ipx-ok / --ipx-warn / --ipx-danger / --ipx-info` 及对应 `-soft`、字体栈、字号阶梯、间距、圆角、阴影、布局基准。改动只发生在 `packages/design-tokens/tokens.css`，再通过 `scripts/sync_design_tokens.py` 下发到两端。
- **Desktop 允许覆盖**：Aurora Blue 品牌色、桌面中性表面与深色底（配合本地打包的 Inter / JetBrains Mono）、外壳与控件尺寸（`--ipx-sidebar-w`、`--ipx-inspector-w`、`--ipx-header-h`、`--ipx-control-h*` 等）以及 focus/selected 主题语义。这些集中在 `desktop/src/herdr-19-ipx-refresh.css` 的最终主题层（`desktop/src/app/main.tsx` 最后加载，定义在 `:root` 以便 portal 继承）；浅色/深色必须成对维护。`style-01-base.css` 只保留旧类名到 canonical `--ipx-*` 的 legacy alias，不再另存一套 palette。
- **禁止**：
  1. 在平台样式里重定义语义四色及其 `-soft`；
  2. 新增共享阶梯以外的字号（字号只取 11/12/13/15/20/24）；
  3. 在页面 CSS 中覆盖 Token。
- 第 1、2 条由 `desktop/src/app/style-guard.test.ts` 校验。

## 使用比例

- 90% 中性色：画布、表面、文本、边框。
- 5% 品牌蓝：主操作、链接、当前导航、选中项。
- 5% 语义色：成功、警告、危险、信息；只表达状态，不表达"好看"。

## 语义映射

| 场景 | Token |
| --- | --- |
| 页面背景 | `--ipx-bg` |
| 卡片/面板/浮层 | `--ipx-surface` |
| 表头/工具栏/次级区域 | `--ipx-surface-2` |
| 主要文本 | `--ipx-ink` |
| 说明文本 | `--ipx-muted` |
| 占位符 | `--ipx-muted-2` |
| 当前导航/主按钮/链接 | `--ipx-brand` |
| 激活导航底 | `--ipx-brand-soft` |
| 成功/在线/已完成 | `--ipx-ok` + `--ipx-ok-soft` |
| 等待/风险提醒 | `--ipx-warn` + `--ipx-warn-soft` |
| 失败/高风险/删除 | `--ipx-danger` + `--ipx-danger-soft` |
| 运行中/中性信息 | `--ipx-info` + `--ipx-info-soft` |
| 图表序列 | `--ipx-data-1..4` |

## 状态与风险必须分开

- 运行状态：queued（中性）、running（信息蓝）、waiting_approval（警告）、completed（成功）、failed（危险）、cancelled（弱文本）。
- 风险等级：low（弱文本/中性）、medium（警告）、high（危险）。
- 不得用同一颜色同时表达"运行中"和"中风险"。

## 对比度

- 正文与背景 ≥ 4.5:1；大字/图标 ≥ 3:1。
- `--ipx-muted-2` 只用于占位符与禁用文本，不用于正文。
- 语义色浅底上的文本必须使用对应深色 token，不使用白色。

## 禁止

1. 渐变、Glow、彩色投影。
2. 用品牌蓝给大段背景或整张卡片上色。
3. 用 violet/cyan 作为装饰强调（图表也不使用）。
4. 在页面 CSS 中新写十六进制颜色。
5. 用透明度制造"更浅的品牌色"充当文本色。
