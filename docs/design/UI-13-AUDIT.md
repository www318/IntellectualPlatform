# UI-13 集成工作区审计

基线：`40ca985 refactor(knowledge): 收敛知识工作区共享组件与状态语义`（UI-12 已完成）
范围：`desktop/src/app/pages/` 下 14 个视图——`ToolsPage`、`PluginsPage`、`PluginDetailPage`、`PluginMarketPage`、`McpPage`、`LocalMcpPage`、`DevicesPage`、`ModelsPage`、`HarnessesPage`、`SkillsPage`、`WorkflowsPage`、`A2APage`、`IntegrationsPage`、`ImPage`，以及 `style.css` / `herdr.css` / `enterprise.css` 中 `cap-*`、`tool-*`、`plugin-*`、`mcp-*`、`device-*`、`model-*`、`harness-*`、`skill-*`、`workflow-*` / `wf-*`、`a2a-*`、`im-*`、`integration-*`、`admin-*`、`ep-*` 相关块
性质：只读审计；本报告之外不修改业务代码，审计结论作为本阶段实施依据。

## 结论

集成工作区 14 个路由视图的数据流完整：能力目录、插件注册/安装/运行时、MCP 端点与工具绑定、本地 MCP 子进程、设备配对与调用明细、模型供应商与 Profile、Harness、Skills、工作流、OAuth/飞书/身份映射/上下文规范、IM 平台都走既有 API；写操作带确认与 toast。**不重写数据层、插件/MCP/设备/模型/工作流/IM 业务与状态机**。缺口集中在六类：

1. **页面头不一致**：7 个视图仍手写页面头。`McpPage`、`DevicesPage`、`ModelsPage`、`HarnessesPage`、`SkillsPage`、`WorkflowsPage` 各自复制一份 `AdminHead`（含 `租户级` 胶囊、返回按钮）；`LocalMcpPage` 直接把 `.page-head admin-head` 写在 JSX 里（`仅本机`）。`PluginDetailPage` 主视图使用私有 `.detail-head`，只在无权限/加载/不可用分支使用 `PageHead`。
2. **共享按钮绕过**：14 个页面共约 230 处 `className="btn ..."`，变体与尺寸靠字符串拼接；`danger` 语义与 `ghost` 返回按钮没有统一入口，也没有 `aria-busy`。`A2APage` 与 `PluginDetailPage` 还有 `<a className="btn">`。
3. **表单控件分散**：`PluginsPage`、`PluginMarketPage`、`PluginDetailPage`、`IntegrationsPage`、`ImPage` 使用 `.ep-form` / `.ep-field` + 原生控件（约 38 个）；`McpPage`、`LocalMcpPage`、`DevicesPage`、`ModelsPage`、`HarnessesPage`、`SkillsPage`、`WorkflowsPage` 使用 `.admin-form` + 原生控件（约 57 个）；筛选区还有大量裸 `input.admin-search` / `select.admin-select`。原生控件被 `<label>` 包裹，标签关联基本成立，但与共享 `Input` / `Select` / `Textarea` 的错误、提示、禁用与焦点语义不一致。
4. **状态语义分散**：
   - 加载态：约 12 处 `.ep-loading`、`.muted-box` 或纯文案，没有 `role="status"`。
   - 错误态：页面级 `.ep-error`、`.io-block danger admin-error` 多数没有 `role="alert"`，也没有原地重试；`IntegrationsPage` 加载失败后只能靠顶部刷新。
   - 空态：`EmptyState` 与 `<p class="ep-muted">还没有…</p>` 混用；插件版本/任务/能力、集成 OAuth/绑定/映射/规范、IM 已配对账号仍是纯文案，没有下一步。
5. **可访问性缺口**：
   - `ToolsPage` 的目录行是 `<button role="listitem">`，覆盖了按钮语义，读屏无法按按钮操作；
   - `PluginDetailPage`、`ImPage`、`IntegrationsPage` 的错误/忙碌提示缺少 `alert` / `status` 语义（部分已有）；
   - `McpPage`、`LocalMcpPage`、`DevicesPage`、`ModelsPage`、`HarnessesPage`、`SkillsPage`、`WorkflowsPage` 的加载与错误没有播报；
   - `PluginDetailPage` 有 10 处内联布局样式，`LocalMcpPage` 有 1 处内联颜色。
6. **Token 与字号**：本组选择器已基本使用 `--ipx-*`，没有发现硬编码十六进制/rgba 颜色；但 `McpPage` / `DevicesPage` 的统计卡用内联 `var(--${tone})` 指向旧别名 `--ok` / `--danger`，`LocalMcpPage` 内联 `var(--ok)`；`.admin-*`、`.cap-*`、`.tool-*` 仍有 30 余处字面量 `11px` / `12px` / `13px`（在阶梯内，但未走 `--ipx-text-*`）。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| 能力中心 | `PageHead` + 裸 `.btn` + 原生筛选 | `PageHead` + `Button` + 共享输入 | 目录行 `role="listitem"` 覆盖按钮语义 | 无 |
| 插件管理 | `PageHead` + `.ep-form` + 原生控件 | `PageHead` + `Button` + `Input` / `Textarea` | 表单与按钮未走原语；加载无 `status` | 无 |
| 插件详情 | 私有 `.detail-head` + 10 处内联样式 | `PageHead` + `Button`；内联布局移入类名 | 主视图绕过页头；版本/任务空态无下一步 | 无 |
| 插件市场 | `PageHead` 操作区里放裸 `input` / `select` | `Toolbar` + 共享输入 | 页头动作区承载筛选，窄屏挤压 | 无 |
| MCP 市场 | 私有 `AdminHead` + 21 处 `.btn` + `.admin-form` | `PageHead` + `Button` + 共享表单 | 页头复制；错误无重试；统计旧 token | 无 |
| 本地 MCP | 手写 `.page-head admin-head` + 原生表单 | `PageHead` + `Button` + 共享表单 | 页头绕过；内联 `var(--ok)` | 无 |
| 本地设备 | 私有 `AdminHead` + 23 处 `.btn` + 原生表单 | `PageHead` + `Button` + 共享表单 | 页头复制；加载/错误无播报 | 无 |
| 模型服务 | 私有 `AdminHead` + 4 个原生表单 | `PageHead` + `Button` + 共享表单 | 页头复制；表单未走原语 | 无 |
| Harness | 私有 `AdminHead` + 3 个原生表单 | `PageHead` + `Button` + 共享表单 | 同上 | 无 |
| Skills | 私有 `AdminHead` + 原生表单 + 原生检索 | `PageHead` + `Button` + 共享表单/输入 | 页头复制；检索受控性差 | 无 |
| 工作流 | 私有 `AdminHead` + 3 个原生表单 | `PageHead` + `Button` + 共享表单 | 页头复制；加载无播报 | 无 |
| A2A | `PageHead` + `<a class="btn primary">` | `PageHead` + `Button` | 链接伪装按钮 | 无 |
| 外部系统 | `PageHead` + `.ep-form` 19 个原生控件 | `PageHead` + `Button` + 共享表单 | 错误无 `alert`/重试；空态无下一步 | 无 |
| 手机与 IM | `PageHead` + `.ep-form` 6 个原生控件 | `PageHead` + `Button` + 共享表单 | 加载/忙碌无 `status`；空态纯文案 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 部分重复。6 份 `AdminHead`、5 份 `AdminInsight`、4 份 `AdminStats`、6 份 `AdminPanel` / `Panel`；`.ep-field` 与 `.admin-form` 各有一套表单样式 |
| 组件是否硬编码颜色 | 语义色未发现字面量；统计卡内联 `var(--ok)` / `var(--danger)` 与 `var(--${tone})` 指向旧别名 |
| 是否使用共享语义 Token | 字号都在阶梯内但大量字面量；焦点环已 Token 化 |
| 键盘导航是否完整 | 行选择多为真实 `<button>` 或带 Enter/Space 的 `role="button"`；`ToolsPage` 的 `role="listitem"` 需要修正 |
| Focus 是否可见 | 全局 `:focus-visible` 与 `.ui-*` 焦点环生效；迁移按钮后沿用 `.btn:focus-visible` |
| Dialog / Popover / Drawer | `McpPage` 使用共享 `Dialog`；`LocalMcpPage` 为内嵌面板；`ImPage` 使用 `PairingDialog` |
| 表格是否支持键盘操作 | `DataTable` 只读；设备调用明细与工作流节点表为只读 `table`，无交互 |
| Icon-only Button 是否有 aria-label | 无 icon-only 按钮；返回按钮带文字与 SVG |
| 页面级重复实现 | 页头 7 处、按钮 230 处、表单 95 处、状态组件 20+ 处 |
| 响应式 | `.admin-split`、`.detail-grid` 在窄屏折列；需复核 1024px 下 MCP 三栏与插件详情双栏 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：页面头与按钮

- 6 个 `AdminHead` 与 `LocalMcpPage` 手写页头替换为共享 `PageHead`；`租户级` / `仅本机` 放入 `meta`，返回动作使用 `Button variant="ghost"`。
- `PluginDetailPage` 主视图改为 `PageHead`，保留版本/状态胶囊与运行时动作。
- 14 个页面的 `.btn` 按钮迁移到共享 `Button`；`primary` / `danger` / `ghost` / `sm` 映射为 `variant` / `size`；异步动作补 `disabled`，保持原有文案。

### Phase 3：状态语义与可访问性

- 加载、错误、空态统一为 `LoadingState` / `ErrorState` / `EmptyState`；页面级错误提供重试，空态说明原因与下一步。
- 修正 `ToolsPage` 目录行语义：`role="list"` 容器内使用真实按钮，选中态用 `aria-current`。
- 补齐 `role="status"` / `role="alert"` / `aria-live`；错误与忙碌提示可被读屏播报。
- 移除 `PluginDetailPage` 的内联布局样式与 `LocalMcpPage` 的内联颜色。

### Phase 4：Token 与响应式

- 统计卡内联 `var(--ok)` / `var(--danger)` 收敛到 `--ipx-ok` / `--ipx-danger`（或统一类名）。
- `.admin-*` / `.cap-*` / `.tool-*` 的字面量字号在改动到的规则内改用 `--ipx-text-*`。
- 复核 1024px 下 MCP 三栏、插件详情双栏、集成/IM 表单列宽。

### Phase 5：验收

- `npm run typecheck`、`npm test -- --run`、`npm run build`。
- 明暗主题与 1024px 截图；键盘检查页面头、行选择与错误重试。
- 独立提交 `refactor(integrations): ...`，不推送。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/pages/ToolsPage.tsx` | 动作与刷新迁移 `Button`；目录行移除覆盖按钮语义的 `role="listitem"`，选中态改用 `aria-current="true"`；加载、空目录、无匹配与详情空态统一 `LoadingState` / `EmptyState` |
| `desktop/src/app/pages/PluginsPage.tsx` | 动作迁移 `Button`；注册表单迁移 `Input` / `Textarea`；错误统一 `ErrorState` 并可重试；加载统一 `LoadingState` |
| `desktop/src/app/pages/PluginDetailPage.tsx` | 三处私有 `.detail-head` 改为 `PageHead`；动作迁移 `Button`；清单与配置表单迁移 `Textarea`；版本、任务、能力、用量空态统一 `EmptyState`；内联布局样式移入 `.detail-*` 类；错误与任务错误补 `alert`，忙碌补 `status` |
| `desktop/src/app/pages/PluginMarketPage.tsx` | 页头搜索与分类迁移 `Input` / `Select`；动作与表单迁移共享原语；错误、加载、忙碌语义统一 |
| `desktop/src/app/pages/McpPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`（`租户级` 进入 `meta`）；21 处动作迁移 `Button`；注册与绑定表单迁移 `Input` / `Select`；错误可重试，加载与统计统一 |
| `desktop/src/app/pages/LocalMcpPage.tsx` | 手写页头替换为 `PageHead`（`仅本机`）；动作迁移 `Button`；表单迁移 `Input` / `Textarea`；错误可重试；内联颜色改用 `--ipx-ok` |
| `desktop/src/app/pages/DevicesPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`；动作迁移 `Button`；注册与重命名表单迁移 `Input`；错误可重试，调用明细加载统一 `LoadingState` |
| `desktop/src/app/pages/ModelsPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`；供应商与 Profile 表单迁移 `Input` / `Select`；错误可重试，加载统一 |
| `desktop/src/app/pages/HarnessesPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`；Harness、供应商与 Profile 表单迁移 `Input` / `Select` / `Textarea`；错误与加载统一 |
| `desktop/src/app/pages/SkillsPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`；导入与编辑器表单迁移 `Input` / `Select` / `Textarea`；列表错误可重试，详情与候选加载统一 |
| `desktop/src/app/pages/WorkflowsPage.tsx` | 私有 `AdminHead` 替换为 `PageHead`；创建、发布与运行表单迁移 `Input` / `Textarea`；错误可重试，加载统一 |
| `desktop/src/app/pages/A2APage.tsx` | 伪装为按钮的链接改为 `Button` + `navigate` |
| `desktop/src/app/pages/IntegrationsPage.tsx` | 动作迁移 `Button`；5 个表单迁移 `Input` / `Select` / `Textarea`；列表空态统一 `EmptyState`；错误可重试，忙碌补 `status` |
| `desktop/src/app/pages/ImPage.tsx` | 动作迁移 `Button`；默认目标与 Telegram 表单迁移 `Input` / `Select`；已配对账号空态统一；错误与忙碌语义统一 |
| `desktop/src/app/ui/Input.tsx` / `Select.tsx` / `Textarea.tsx` | 新增 `fieldClassName` 支持页面级栅格；`Select` 支持 children 选项，保留动态选项的原生写法 |
| `desktop/src/app/ui/ui.test.tsx` | 新增 2 个用例：`fieldClassName` 应用到包裹层、`Select` children 选项 |
| `desktop/src/style.css` | 补 `.detail-block` / `.detail-tags`、页头筛选控件宽度、`.admin-form .ui-field` 跨列与最小宽度 |
| `desktop/src/enterprise.css` | 补 `.ep-form` 内 `.ui-field` / `.ui-label` / 控件的布局与字号兼容 |

### 行为变化

- 7 个手写页面头回到共享 `PageHead`：`租户级` / `仅本机` 通过 `meta` 展示，返回、刷新与主要动作使用标准按钮。
- 约 230 处 `.btn` 迁移到共享 `Button`：`primary` / `danger` / `ghost` / `sm` 映射为 `variant` / `size`，保留 `type="submit"` 与 `disabled`。
- `.ep-form` 的 38 个控件与 `.admin-form` 的文本/选择/多行控件迁移到 `Input` / `Select` / `Textarea`；跨列字段使用 `fieldClassName="span-2"`。
- 页面级加载、错误与空态统一为 `LoadingState` / `ErrorState` / `EmptyState`；错误可原地重试，空态说明原因与下一步。
- 能力目录行恢复按钮语义：读屏按按钮播报，选中态通过 `aria-current` 暴露。
- 错误提示补 `role="alert"`，忙碌提示补 `role="status"` 与 `aria-live`。
- 统计卡与本地运行时状态不再引用旧 `--ok` / `--danger` 别名。
- `Select` 在保留 `options` 数组的同时支持 children，动态 `<option>` 不需要改写为数组。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 52 个文件、358 个用例全部通过（新增 2 个） |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 17 张，位于 `.screenshots/ui13-after/`（本地产物，不入库） |
| 1024px | MCP、模型服务、外部系统在 1024px 下无横向溢出，表单与页头动作可用 |
| 控制台 | 截图脚本无 `pageerror` 与 console error |
| 页面头 | 12 个主要视图均渲染共享 `PageHead`，标题与描述完整 |

## 遗留问题

1. `.admin-form` 与 `.ep-form` 的复选框组、隐藏字段、带 `ref` 的搜索框仍使用原生控件：复选框保留原生语义，`ref` 搜索框需要共享 `Input` 支持转发 ref 后再迁移。
2. 各页面私有的 `Panel` / `AdminPanel` 小组件仍在 14 个页面重复，属于跨工作区重构，本阶段不合并。
3. `PluginDetailPage` 的运行时、任务与 trace 内嵌详情仍使用 `ep-muted` 作为子项提示，不单独使用页面级 `EmptyState`。
4. 统计卡颜色仍以内联 `var(--ipx-*)` 表达，尚未抽成 `StatStrip` 之类共享组件；`AdminStats` 的 6 份重复实现留待信息架构阶段。
5. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改插件、MCP、设备、模型、Harness、Skills、工作流、OAuth/飞书、IM 的 API、状态机与数据结构。
- 不重写 `.admin-split` / `.detail-grid` 等布局骨架，不引入新的 UI 依赖。
- 不把只读 `table` / `DataTable` 改造成可编辑表格。
- 不合并各页面私有的 `Panel` 小组件（属于跨工作区重构）。

