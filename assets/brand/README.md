# IPX Brand Assets V1.0

`Intellectual Platform` / `IPX` — **From Knowledge to Action.（从知识到行动）**

所有矢量文件都是手工绘制的路径，不依赖外部字体，可无损缩放。

## 色彩

| 名称 | 色值 | Token |
| --- | --- | --- |
| 深空黑 | `#0B1026` | `--space-dark` |
| 智能蓝 | `#2563EB` | `--brand` |
| 科技紫 | `#7C3AED` | `--brand-violet` |
| 连接青 | `#38BDF8` | `--brand-cyan` |

`web/src/app.css` 的 `:root` 是这些 token 的唯一落点。

## 文件

| 文件 | 用途 |
| --- | --- |
| `svg/ipx-logo-color.svg` | 浅色背景横版 Logo（深色字标） |
| `svg/ipx-logo-on-dark.svg` | 深色背景横版 Logo（白色字标） |
| `svg/ipx-logo-black.svg` | 单色黑，打印与浅色文档 |
| `svg/ipx-logo-white.svg` | 单色白，深色背景 |
| `svg/ipx-symbol-color.svg` | 独立品牌符号 |
| `svg/ipx-symbol-black.svg` / `-white.svg` | 单色符号 |
| `svg/ipx-app-icon.svg` | 应用图标（深空黑圆角底） |
| `svg/ipx-app-icon-light.svg` | 应用图标（白底） |
| `svg/ipx-favicon.svg` | Favicon 源 |
| `png/` | 横版 Logo 与符号的位图导出版 |
| `icons/ipx-app-icon-*.png` | 16–1024 多尺寸应用图标 |
| `icons/ipx-app-icon.ico` | Windows 图标 |
| `icons/ipx-app-icon.icns` | macOS 图标 |

## 使用位置

- **Web**：`web/public/` 下的 `favicon.svg`、`favicon.ico`、`apple-touch-icon.png`、
  `icon-192.png`、`icon-512.png`、`site.webmanifest`、`brand/`，构建后由 API 挂在
  `/static/*`；`web/index.html` 里的图标链接必须带 `/static/` 前缀。
- **Desktop**：`desktop/src-tauri/icons/`，并在 `tauri.conf.json` 的 `bundle.icon` 中登记。
- **GitHub / 文档**：直接用 `svg/ipx-logo-color.svg`。

## 约束

- 符号四周留白不小于符号高度的 1/4，不要拉伸或改色。
- 字标 `IPX` 与符号间距不要小于符号宽度的 1/8。
- 深色背景用 `ipx-logo-on-dark.svg`，浅色背景用 `ipx-logo-color.svg`。
- 图标尚未在 macOS / Windows 实际安装包中验证，也未做商标检索。
