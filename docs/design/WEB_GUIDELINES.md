# IPX Web Guidelines

适用于 `web/`（React 19 + Vite）。Desktop 见 `DESKTOP_GUIDELINES.md`。

## 外壳

- 侧栏 224px（折叠 56px）；主区背景 `--ipx-bg`。
- `<900px`：侧栏变为抽屉；新增 48px 顶栏（菜单按钮 + 当前页标题）；抽屉打开时焦点锁定，Esc 关闭。
- 主区 padding `24px 28px 40px`；内容最大宽度 **1280px**；区块间距 24。
- 表单/详情页容器 720px；列表页全宽。

## 导航

- 4 组：工作 / 知识 / 自动化 / 管理；21 个入口全部保留。
- 组标题 11/500 `--ipx-muted`；条目高 30；激活态浅底 + 2px 左标记。
- 侧栏底部：服务状态、通知、账户、退出；不放大卡片。

## 页面结构

- 每页一个 H1（20/600）+ 副标题（12）；主操作在右。
- 面板：1px 边框 + 圆角 8，无阴影；禁止卡片嵌套。
- 列表优先于卡片；统计使用 StatStrip，最多 4 项。

## 样式实现

- 只使用 `--ipx-*` token；`web/src/styles/tokens.css` 由脚本生成，不手改。
- 页面 CSS 放在 `web/src/pages/*.css`；组件样式放 `web/src/styles/ui.css`。
- 禁止新增全局标签选择器覆盖组件；禁止 `!important`（除 `[hidden]`）。
- 旧 token 别名迁移完成后删除。
- 按钮/表格/弹层/Tabs 一律使用 `web/src/components/ui.tsx` 的共享原语；禁止新增 `.button`、`.cx-primary-button`、`.cx-secondary-button` 或裸 `<button className="ipx-button">`。
- 页面 CSS 只引用组件类（`.ipx-button`、`.ipx-button.is-primary`）做布局微调，不重定义高度与颜色。

## 响应式

断点：`1280`（宽屏收紧）、`1024`（双栏变单栏）、`900`（侧栏抽屉）、`640`（紧凑间距）。

- 1440/1024/390 均不得横向滚动。
- 表格在 <900 时允许横向滚动容器，但页面本身不滚动。
- 操作按钮在窄屏换行而不是截断文字。

## 无障碍

- 所有图标按钮有 `aria-label`；导航当前项 `aria-current="page"`。
- 焦点环使用 `--ipx-focus`，不允许 outline:none 无替代。
- 色彩对比 ≥ 4.5:1（正文）；状态必须同时有文本。
- 支持 `prefers-reduced-motion`。
- 跳过导航链接保留。

## 演示模式

- `?demo=1` 必须覆盖全部 21 视图所需接口，供设计验收。
- 演示数据修改不得影响生产请求路径。

## 验收

1. `npm run typecheck && npm run build`
2. `node scripts/ui_snapshot.mjs`（仓库根目录）
3. 检查 1440/1024/390 截图与控制台错误
4. `web-design-guidelines` 审查改动文件
