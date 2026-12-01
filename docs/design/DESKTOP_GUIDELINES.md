# IPX Desktop Guidelines

适用于 `desktop/`（vanilla TypeScript + Tauri）。Web 见 `WEB_GUIDELINES.md`。

## 外壳尺寸（保持）

| 区域 | 尺寸 |
| --- | --- |
| titlebar | 40px（macOS 左侧留 78px 给交通灯） |
| statusbar | 30px |
| sidebar | 228px，折叠 64px |
| inspector | 296px，可隐藏 |
| main | 剩余空间，独立滚动 |

不改这些尺寸；改造集中在视觉、层级与组件一致性。

## 视觉

- 表面：`--ipx-surface` / `--ipx-surface-2`；边框 `--ipx-line`。
- 品牌 mark：纯色容器，无渐变、无投影。
- 主按钮：实色品牌蓝；无渐变。
- 静态面板无阴影；只有浮层使用 `--ipx-shadow-overlay`。
- 标题：页面 H1 20/600；面板 15/600；不使用 eyebrow 与装饰图标。

## 双模式

- Workspace：工作台、需要你、AI 对话、任务、Agent、知识库。
- Professional：概览、配置（Harness/Agent/工具/Skills/模型）、编排（工作流）、执行（运行/需要你/团队/审批/设备/监控）、代码工作台。
- 两种模式共享导航组件；切换模式保留当前语义位置或回到模式默认页。
- 不删除入口，不改变 hash 路由格式。

## 命令面板

- `⌘K` 打开；宽 560；输入 36；结果行 34；遮罩 + 浮层阴影。
- 覆盖：全部视图跳转、新建对话、刷新数据、切换模式、折叠侧栏/Inspector。
- 键盘：↑↓ 移动、Enter 执行、Esc 关闭；打开时焦点在输入框。
- 结果分组：导航、动作；每组不超过 8 项，超出可滚动。

## Inspector

- 只展示与当前视图相关的上下文：服务状态、当前对象、下一步、快捷动作。
- 不重复主区列表；无相关内容时显示一句说明 + 一个动作。
- 宽度 296；内边距 12-16；标题 11/500 muted。

## 列表与表格

- 行高 32-36；状态列固定宽；操作靠右。
- 统计使用 StatStrip，最多 4 项；0 值不与主指标同权。
- 空状态无装饰图标；提供主操作。

## 代码工作台

- 保留文件树、编辑器、终端、浏览器、搜索、Git 面板。
- 工具栏高度统一 32-36；面板边框 1px；Tab 高 30-32。
- 终端使用等宽字体；状态色只表达运行状态。
- 1024 宽窗口下不得出现面板重叠或横向页面滚动。

## 无障碍与键盘

- 所有可交互元素可 Tab 到达；焦点可见。
- 快捷键不与输入框冲突；`⌘B` 折叠侧栏、`⌘K` 命令面板。
- 图标按钮有 `aria-label` 与 tooltip。
- 支持 `prefers-reduced-motion`。

## 验收

1. `npm run typecheck && npm run build`
2. Tauri dev 窗口登录并逐页检查
3. `node scripts/ui_snapshot.mjs` 生成 1440/1024 截图
4. 检查折叠、Inspector、命令面板与 1024 宽布局
