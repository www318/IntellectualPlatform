# 桌面终端功能实现 Tasks

- [x] T1 增加终端常量与高度读取/持久化，初始化高度与标签序号。
- [x] T2 `startTerminal` 支持恢复已有 PTY 会话、5 个标签上限、UUID、cwd 与序号标题、创建后聚焦。
- [x] T3 `toggleTerminal` / `selectTerminalTab` / `closeTerminalTab` 补齐焦点与状态复位。
- [x] T4 高度拖拽上限与 `localStorage` 持久化。
- [x] T5 实现 `bindTerminalRun` 与 `api.agentRuns(20)` 加载最近 Run。
- [x] T6 `TerminalPanel` 的 Run 下拉改为受控并接真实绑定，补「详情」跳转。
- [x] T7 打开/切换工作区后停止并复位终端。
- [x] T8 运行 `npx tsc --noEmit` 与 `npx vitest run`（34 用例通过）。
- [x] T9 在 Tauri 实机验证：`echo hello` 真实输出、新建/切换/关闭标签、Run 下拉列出真实运行并绑定成功（出现「详情」与成功提示）。高度记忆与会话恢复逻辑与旧实现一致，已通过类型检查与代码核对；恢复需 WebView 重载才能触发。
- [x] T10 终端独占主区时修复拖拽缩放：改为固定高度贴底，拖拽条命中区 10px，实机拖拽高度增加约 95px。
- [x] T11 拖拽上限改为主区父容器实际高度，实机可把终端一路拉到主区最顶部。
- [x] T12 目录面板支持左右拖拽：`--files-width` 接入工作区布局，宽度 180–560px 并持久化；实机拖窄约 100px 生效。
