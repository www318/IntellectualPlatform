# UI-07 Desktop 共享组件审计

基线：`5cfdd25640c5051918aebb363c18a7d3296e53c0`（UI-06 Web 共享原语已完成）
范围：`desktop/src/app/ui/**`、`desktop/src/style.css`、`desktop/src/herdr.css`、`desktop/src/enterprise.css`、`desktop/src/tokens.css`、`packages/design-tokens/tokens.css`、`docs/design/COMPONENT_RULES.md`、`COLOR_TOKENS.md`
性质：只读审计，除本报告外不修改业务代码。

## 结论

Desktop 已经有一整套行为原语，**不需要重写组件**；缺口集中在三类：

1. **尺寸不规范**：组件没有消费 UI-01 的桌面控件 Token。按钮实际高度 30 / 26 / 34px，输入框 30px；Token 定义的是 32 / 34 / 38px。
2. **样式层级重复**：`style.css` 同一组件存在多轮覆盖块（`5xx` 基础、`58xx`、`62xx`、`80xx`），`herdr.css` 又有一套 `ui-*` 块；`.btn.small` 是未使用的重复变体。
3. **少数行为与语义缺陷**：多弹层叠加时 Esc / Tab 会同时作用于下层弹层；Popover 使用 `aria-modal="false"`；Toast 计时器在手动关闭后未清理；DataTable 行内键盘只支持 Enter；空状态图标被 CSS 隐藏但 DOM 仍在。

## 组件差异矩阵

| Component | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| Button | 变体 primary/secondary/ghost/danger；size sm/md/lg；loading；iconOnly；高度 30/26/34 | 消费 `--ipx-control-h-sm/xs/lg`（32/28/38）；保留变体与 loading 语义 | 尺寸未 Token 化；`.btn.small` 未使用重复变体；`.admin-actions` 写死 30px；无尺寸/focus 测试 | `ui.test.tsx` 4 例（变体/loading/iconOnly），缺 size/focus |
| Input | label/hint/error 通过 for/id、aria-invalid、aria-describedby 关联；高度 30 | 高度 `--ipx-control-h`（34）；补 disabled 视觉 | 未用桌面 Token；无 disabled 样式；无 focus 断言 | `ui.test.tsx` 3 例 |
| Select | 与 Input 同一套字段语义；高度 30 | 同 Input | 同上 | `ui.test.tsx` 1 例 |
| Tabs | role=tablist/tab、roving tabIndex、←/→/Home/End；胶囊背景、高 24 | 高 32、2px 品牌色下划线、无胶囊背景（COMPONENT_RULES） | 视觉规范不符；无 `aria-orientation` | `Tabs.test.tsx` 3 例 |
| Dialog | portal、role=dialog、aria-modal、labelledby、焦点进入/恢复、Tab 循环、Esc、遮罩、背景 inert | 多弹层叠加时只让最上层响应 Esc/Tab | 未分层；嵌套时下层也会响应 | `Dialog.test.tsx` 6 例 |
| Drawer | 与 Dialog 共用 `useModalBehavior`；左右侧、独立滚动 | 同 Dialog | 同 Dialog | `Drawer.test.tsx` 4 例 |
| Popover | 锚点定位、外部点击、Esc、焦点进入/恢复 | 去掉 `aria-modal="false"`；纳入弹层 Esc 栈 | 非模态弹层误用 modal 语义；与 Dialog 同时打开时 Esc 会都关闭 | `Popover.test.tsx` 4 例 |
| Toast | Provider + 最多 4 条、live region、error 常驻、action | 手动关闭/卸载时清理计时器 | 计时器数组只增不减 | `ui.test.tsx` 4 例 |
| DataTable | 排序 aria-sort、行点击、Enter、空/加载/错误态、分页回调；pager 用裸 `.btn` | `scope="col"`；可排序未激活 `aria-sort="none"`；Space 打开行；空态可带描述/动作；pager 用 Button | 键盘/表头语义不完整；空态无下一步；分页按钮绕过原语 | `DataTable.test.tsx` 9 例 |
| StateViews | EmptyState/LoadingState/ErrorState；EmptyState 接受 icon | 移除被 CSS 隐藏的 icon DOM 与 prop；保留 title/description/action | `.empty-mark { display:none }` 使 icon 完全不可见，属死代码 | `ui.test.tsx` 3 例 |
| PageHead / Toolbar | 标题、描述、meta、actions；工具条左右分区 | 保持 | 无 | `ui.test.tsx` 2 例 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 是。`.btn` 在 `style.css:579/6208`、`herdr.css:144` 三层；`.page-head` 在 `553/5871/8073`；`.empty-mark` 两处且后者直接隐藏；`enterprise.css` 的 `.btn.small` 无调用方 |
| 组件是否硬编码颜色 | 否。`app/ui` 全部通过 `style-guard.test.ts` 的字面量颜色检查 |
| 是否使用共享语义 Token | 部分。颜色/字号/间距已用 Token；控件尺寸仍写死 30/26/34 |
| 键盘导航是否完整 | Tabs 完整；Dialog/Drawer 焦点陷阱完整；DataTable 行只支持 Enter；Popover 无 Tab 约束（非模态，符合预期） |
| Focus 是否可见 | 全局 `:focus-visible`（`style.css:8101`）覆盖按钮/链接；Input/Select 使用 `--ipx-focus`；无逐组件回归断言 |
| Dialog 是否正确管理焦点 | 单层正确；多层叠加时 Esc/Tab 会命中下层 |
| 表格是否支持键盘操作 | 表头排序按钮可 Tab/Enter；行仅 Enter |
| Icon-only Button 是否有 aria-label | 共享 `Button iconOnly` 要求调用方传 `aria-label`；Dialog 关闭按钮已带；页面内仍存在原生 icon-only 按钮，需在页面批次中逐页补 |
| 页面级重复实现 | 63 处 `EmptyState` 已统一；`CollaborationsPage` 仍有一份手写空态（`.collab-empty` + `.empty-mark`）；CommandPalette / ContextPreview / 侧栏账号菜单是专用弹层，暂不强行合并 |

## 本批修改范围（Phase 2-5）

- Phase 2：Button 消费控件尺寸 Token；Input/Select 高度 Token 化并补 disabled；Tabs 按规范改为 32px 下划线；补 `aria-orientation`。
- Phase 3：`modal.ts` 增加弹层栈，Esc/Tab 只作用于最上层；Popover 去掉 `aria-modal="false"` 并纳入 Esc 栈；Toast 计时器按 id 清理。
- Phase 4：DataTable 补 `scope`、`aria-sort="none"`、Space 行操作、空态描述/动作；TablePager 改用 `Button`。
- Phase 5：`ConfirmProvider` 底部按钮改用 `Button`；`CollaborationsPage` 手写空态迁移到 `EmptyState`；KnowledgeGraph 4 处 icon prop 随 EmptyState 一起移除。
- 清理：删除未使用的 `.btn.small`、`.empty-mark` 规则与 EmptyState icon 死代码。

## 修改文件清单

- 组件：`desktop/src/app/ui/{Tabs,Popover,Toast,DataTable,StateViews}.tsx`、`desktop/src/app/ui/modal.ts`；Button / Input / Select / Dialog / Drawer 代码未改，尺寸与共用行为通过样式和 `modal.ts` 生效
- 测试：`desktop/src/app/ui/{ui, DataTable, Dialog, Popover, Tabs}.test.tsx`
- 应用层：`desktop/src/app/confirm.tsx`、`desktop/src/app/pages/CollaborationsPage.tsx`、`desktop/src/app/knowledge-graph/KnowledgeGraphPage.tsx`
- 样式：`desktop/src/style.css`、`desktop/src/herdr.css`、`desktop/src/enterprise.css`
- 规范：`docs/design/COMPONENT_RULES.md`

## 验证结果

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 47 个文件、333 个用例全部通过（新增嵌套弹层 Esc、Popover 语义、Button size、DataTable Space/空态/aria-sort 共 6 个断言场景） |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| Light / Dark 截图 | 14 张，位于 `docs/design/audit/2026-12-05-ui07/`（本地审计产物，不入库） |
| 键盘 / 焦点 | Tabs 方向键与 Home/End、Dialog 焦点进入/恢复与 Tab 循环、嵌套弹层仅最上层响应 Esc、DataTable Enter/Space 均由测试覆盖 |
| 页面回归 | 任务中心、审批中心、模型、技能、设备、首页、收件箱逐页截图检查，无布局破坏 |

## 遗留问题

1. 页面仍有 400+ 处直接使用 `className="btn"`；本批未做批量替换，后续按页面批次迁移到 `<Button>`。
2. `CommandPalette`、`ContextPreview`、侧栏账号菜单仍为专用弹层，未合并到 Dialog/Popover；它们的焦点行为需在对应工作台批次单独验证。
3. `style.css` 仍保留多轮历史覆盖块；本批只收敛了尺寸与重复规则，未做整文件重排，避免大范围视觉回归。
4. 页面级 icon-only 按钮的 `aria-label` 尚未逐页审计，已列入后续页面迁移检查项。

## 明确不做

- 不合并 Desktop 与 Web 的 React 实现。
- 不把页面上 400+ 处 `className="btn"` 一次性改成 `<Button>`；本批只迁移共享层与 1 个页面重复空态。
- 不改后端 API、请求逻辑、业务数据结构与专业工作区布局。
- 不引入新的 UI 依赖。
