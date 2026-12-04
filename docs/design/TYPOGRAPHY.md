# IPX Typography

## 字体

- UI：`-apple-system, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif`
- 代码/ID/路径：`ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace`

不使用外部 Web Font；不引入第二套展示字体。

Desktop 例外（UI-01）：桌面端在 `desktop/src/style.css` 的桌面覆盖块里改用**本地打包**的 Inter 与 JetBrains Mono（`desktop/src/assets/fonts/`），CJK 仍回落平台字体；不引入网络字体。

## 阶梯

| 级别 | 字号/行高 | 字重 | 用途 |
| --- | --- | --- | --- |
| caption | 11 / 1.4 | 500 | 标签、表头、辅助说明、快捷键 |
| control | 12 / 1.4 | 400-500 | 按钮、输入、次要信息 |
| body | 13 / 1.4 | 400 | 正文、列表、表格 |
| section | 15 / 1.4 | 600 | 面板/区块标题 |
| page | 20 / 1.3 | 600 | 页面唯一 H1 |
| hero | 24 / 1.25 | 600 | 仅登录/欢迎首屏 |

原则：
- 一个页面只允许一个 page 级标题。
- 面板标题使用 section；不再在面板内重复页面标题。
- 11px 只用于标签与辅助，不用于正文。

### 桌面端语义别名（UI-01）

桌面端在覆盖块里补齐了缺失层级，并给出语义别名；页面与外壳只引用别名，不再写裸字号。

| 别名 | 值 | 用途 |
| --- | --- | --- |
| `--ipx-fs-page` | 22px（`--ipx-text-22`） | 页面 H1 |
| `--ipx-fs-section` | 16px（`--ipx-text-16`） | 面板/区块标题 |
| `--ipx-fs-body` | 14px（`--ipx-text-14`） | 正文 |
| `--ipx-fs-aux` | 12px | 辅助信息、标签栏文字 |
| `--ipx-fs-table` | 13px | 表格内容 |
| `--ipx-fs-code` | 13px | 代码、ID、路径 |

共享源的 `--ipx-text-11/12/13/15/20/24` 取值不变；新增的 14/16/22 只在桌面端覆盖块里定义。

## 字重

仅 400 / 500 / 600。禁止 650、700、800；禁止用字重制造层级，层级优先靠字号与间距。

## 数字

- 统计值、表格数字、Token/Cost/耗时：`font-variant-numeric: tabular-nums`。
- 数字与单位之间保留空格（`128 ms`、`$4.82`）。
- 大数字不添加彩色背景或图标。

## 中文排版

- 中文与英文/数字之间不强制加空格，但保持同一页面一致。
- 标题不加字距；不使用全大写英文作为分组标题。
- 正文最大行宽约 72 个中文字符；Web 内容区最宽 1280px，长文详情页 720px。

## 禁止

1. 全大写分组标签、`letter-spacing` 加宽。
2. 标题里单个词变色/斜体强调。
3. 每段标题上方的 eyebrow 小标签。
4. 使用 27/32/36px 等未定义字号。
5. 用 11px 承载需要阅读的正文。
