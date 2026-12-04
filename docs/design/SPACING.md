# IPX Spacing, Radius, Elevation

## 间距

4px 基准：`--ipx-space-1..10` = 4/8/12/16/20/24/32/40/48/64。

| 场景 | 值 |
| --- | --- |
| 图标与文本 | 8 |
| 控件内水平 padding | 10-12 |
| 表单字段间距 | 12 |
| 卡片/面板内 padding | 12-16 |
| 区块间距 | 24 |
| 页面顶部/左右（Web） | 24 / 28 |
| 页面底部 | 40 |
| 桌面面板内 padding | 12-16 |

规则：
- 不使用 5/7/9/13/18/22/26 等非阶梯值。
- 相邻两个间距必须有层级差（如 8 与 16），不使用 12 与 14 这种不可辨差异。

## 圆角

| Token | 值 | 用途 |
| --- | --- | --- |
| `--ipx-radius-xs` | 4 | chip、状态点容器、小标签 |
| `--ipx-radius-sm` | 6 | 按钮、输入、导航项 |
| `--ipx-radius-md` | 8 | 面板、卡片、下拉 |
| `--ipx-radius-lg` | 10 | Dialog、Command Palette |

禁止：12/16px 卡片圆角；同一页面出现两种以上卡片圆角；给表格行加圆角。

桌面端（UI-01）在覆盖块里提供两个语义别名，取值与上表一致：控件用 `--ipx-radius-control`（6），面板与卡片用 `--ipx-radius-card`（8）。

## 阴影

只允许 `--ipx-shadow-overlay`，用于 Dialog、Dropdown、Command Palette、Toast。

- 静态面板：1px `--ipx-line` 边框，无阴影。
- 悬停：只改边框或背景，不加深阴影。
- 禁止 `shadow-brand`、彩色投影、多层阴影。

## 层级

| Token | 值 | 用途 |
| --- | --- | --- |
| `--ipx-z-sticky` | 10 | 吸顶表头/工具栏 |
| `--ipx-z-overlay` | 100 | 遮罩/Dialog |
| `--ipx-z-toast` | 200 | Toast |
| `--ipx-z-command` | 300 | 命令面板 |

## 布局节奏

- Web：页面 H1 下 4px 副标题，再 24px 进入内容；区块之间 24px；列表行 36px。
- Desktop：titlebar 42 / main / statusbar 26；面板间距 8-12；列表行 32-36。
- 卡片内不再嵌套卡片；需要分组时使用 1px 分隔线或 `--ipx-surface-2` 次级背景。
