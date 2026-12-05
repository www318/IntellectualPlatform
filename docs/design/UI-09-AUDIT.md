# UI-09 Command Center 审计

基线：`7d079bc refactor(agent-board): 收敛看板共享组件与状态语义`（UI-08 已完成）
范围：`desktop/src/app/pages/AgentCommandCenterPage.tsx`、`desktop/src/app/pages/agent-command-center/**`、`desktop/src/enterprise.css` 的 `.acc-*` 样式块、`desktop/src/app/ui/**`、`docs/design/COMPONENT_RULES.md`、`COLOR_TOKENS.md`
性质：只读审计；本报告之外不修改业务代码，审计结论作为本阶段实施依据。

## 结论

指挥中心的数据流（`api` 取数 → 页面 store → 画布 / Inspector / 时间线订阅）、按 sequence 增量续订事件、拓扑分层布局都是完整的，**不重写页面与数据层**。缺口集中在四类：

1. **共享原语绕过**：页面标题、连接状态、时间线筛选、Inspector 页签、底部动作、空/加载/错误态均为页面私有写法；`AgentInspector.tsx` 仍使用 `button.btn.sm`。
2. **可访问性缺口**：Inspector 页签只有 `role="tablist"`，缺少 roving tabIndex、方向键与 `tabpanel`；画布节点全部 `tabIndex=0`、只响应 Enter、没有选中语义；连接状态变化没有 `aria-live`。
3. **状态语义缺口**：根任务列表用 `<p>` 表示加载与错误且无重试；任务树加载失败只显示在左侧；切换任务时旧画布继续显示且没有“加载中”反馈；空态缺少下一步动作。
4. **样式违规与响应式缺口**：`.acc-conn` 自造 999px 胶囊、`.acc-tab` 与共享 Tabs 重复、`.acc-node:hover` 使用浮层投影、节点状态与元信息使用 10px 字号、选中态用外发光环；1080px 以下堆叠后滚动与层级未处理，760px 无断点。

## 组件差异矩阵

| 区域 | Current | Target | Gap | Tests |
| --- | --- | --- | --- | --- |
| 页面标题 | 手写 `.acc-header` + `h1` + 副标题 | 共享 `PageHead`（标题 / 说明 / meta / actions） | 绕过标题原语，样式规则与全站不一致 | 无页面测试 |
| 连接状态 | `.acc-conn` 自造胶囊，`live/reconnecting` 仅换边框色 | 共享 `.chip` 语义色 + `role="status"` `aria-live="polite"` | 圆角/高度不合规；读屏不播报连接变化 | 无 |
| 任务导航 | 原生按钮 + `.acc-nav-item` | 保留卡片结构，补 `aria-current` 与选中语义 | 选中项不可被读屏识别 | 无 |
| 任务导航状态 | `<p class="acc-empty">加载中` / 错误文案 / `.ws-placeholder` 空态 | `LoadingState` / `ErrorState`（重试）/ `EmptyState`（下一步） | 状态语义混用、错误无重试、空态无动作 | 无 |
| 任务切换 | 直接替换 `activeRootId`，旧树继续显示 | 顶部 `treeLoading`，画布显示加载态；失败显示 `ErrorState` + 重试 | 切换期间画布与任务不一致 | 无 |
| 拓扑画布节点 | `role="button"`、全部 `tabIndex=0`、仅 Enter、无选中语义 | 保留卡片，补 `aria-pressed`、Space、roving tabIndex、方向键/Home/End | 键盘路径冗长且无法在节点间移动 | 无 |
| 画布空态 | `.ws-placeholder` | 共享 `EmptyState` | 页面私有空态 | 无 |
| 画布连线 | `to` 缺失时回退到 `runs[0]` 坐标 | 缺失端点直接不渲染 | 可能画出错误连线 | 无 |
| Inspector 页签 | 手写按钮 + `role="tablist"`，无键盘 | 共享 `Tabs` + `role="tabpanel"` | 缺 `aria-selected` 联动、方向键、roving tabIndex | 无 |
| Inspector 空态 | `.ws-placeholder` | 共享 `EmptyState` | 页面私有空态 | 无 |
| Inspector 底部动作 | `button.btn.sm` | 共享 `Button size="sm"` | 绕过原语 | 无 |
| 时间线筛选 | `.acc-tab` 按钮，无 ARIA | `Button size="sm"` 切换组 + `aria-pressed` | 筛选不是页签，语义错误 | 无 |
| 时间线空态 | `<p class="acc-empty">` | 共享 `EmptyState`，筛选为空时提供“显示全部” | 空态无下一步 | 无 |
| 时间线行 | 固定 5 列网格 | 保留结构，760px 重排为三列三行 | 窄屏横向溢出 | 无 |

## 专项检查

| 检查项 | 结果 |
| --- | --- |
| CSS 是否重复定义组件样式 | 是。`.acc-conn*` 复制 Chip 语义；`.acc-tab*` 复制 Tabs 语义；`.acc-empty` 复制空态语义 |
| 组件是否硬编码颜色 | 否。`.acc-*` 已全部引用 `--ipx-*` Token |
| 是否使用共享语义 Token | 是。颜色、边框、字号基座均为 Token；仅 10px 字号与 999px 圆角越界 |
| 键盘导航是否完整 | Inspector 页签缺方向键；画布节点只能逐个 Tab，节点间无方向键移动 |
| Focus 是否可见 | 全局 `:focus-visible` 覆盖，但 `.acc-node` 没有内缩焦点环，画布滚动容器边缘可能裁切 |
| Dialog / Popover / Drawer | 本页不使用弹层，无需验收焦点陷阱 |
| 表格是否支持键盘操作 | 本页无 DataTable；时间线为只读列表 |
| Icon-only Button 是否有 aria-label | 本页没有 icon-only 按钮 |
| 页面级重复实现 | 标题、连接胶囊、页签、筛选、空/加载/错误态、底部按钮 6 处 |
| 响应式 | 1080px 以下三栏堆叠但未处理滚动与各面板高度；760px 无断点，时间线 5 列会溢出 |
| 实时刷新 | 5 秒轮询；事件失败只标记“重连中”，不打断画布，符合预期 |

## 实施计划

### Phase 1：只读审计（本报告）

不修改业务代码。

### Phase 2：结构与原语对齐

- 标题区改用 `PageHead`；连接状态改用共享 `.chip`，统计 Chip 保留。
- 任务导航补 `aria-current`；底部动作改用 `Button`。
- 时间线筛选改为 `Button` 切换组（`aria-pressed`），不使用页签语义。

### Phase 3：可访问性与状态语义

- Inspector 页签改用共享 `Tabs`，面板补 `role="tabpanel"`。
- 画布节点补 `aria-pressed`、Space、roving tabIndex、方向键（父/子/上下）与 Home/End。
- 根列表与任务树分别使用 `LoadingState` / `ErrorState`（可重试）/ `EmptyState`（含下一步）。
- 切换任务显示画布加载态；后台轮询失败不清空已展示的任务树。

### Phase 4：样式收敛

- 删除 `.acc-conn*`、`.acc-tab*`、`.acc-empty*`、`.acc-header*` 中已被共享原语覆盖的规则。
- 节点 hover 去掉浮层投影，选中态改为内缩描边；补内缩 `:focus-visible`。
- 10px 字号统一为 11px；状态胶囊圆角回收为 Token。
- 1080px 堆叠补齐滚动与面板高度；新增 760px 断点重排时间线行与键值表。

### Phase 5：验收

- 新增 `AgentCommandCenterPage.test.tsx`：树与统计、Inspector 方向键、筛选空态、首载失败重试。
- `tsc --noEmit`、全量单元测试、`vite build`。
- 明暗主题与 1024px 截图、键盘焦点验证。

## 实施结果

### 修改文件

| 文件 | 变更 |
| --- | --- |
| `desktop/src/app/pages/AgentCommandCenterPage.tsx` | 标题改用 `PageHead`；连接状态改用共享 Chip 并带 `aria-live`；任务列表加载 / 错误 / 空态统一；任务树单独记录加载与错误；切换任务时进入加载态；导航项补 `aria-current`；状态枚举转中文 |
| `desktop/src/app/pages/agent-command-center/AgentTreeCanvas.tsx` | 节点补 `aria-pressed`、描述性 `aria-label`、Space、roving tabIndex 与方向键 / Home / End；空 / 加载 / 错误态统一；缺失端点的连线不再错误回退；空态提供“打开任务中心” |
| `desktop/src/app/pages/agent-command-center/AgentInspector.tsx` | 页签改用共享 `Tabs` 并补 `role="tabpanel"`；空态改用 `EmptyState`；底部动作改用 `Button` |
| `desktop/src/app/pages/agent-command-center/ExecutionTimeline.tsx` | 筛选改为 `Button` 切换组 + `aria-pressed`；空态改用 `EmptyState`，筛选为空时提供“显示全部”；条数使用 `aria-live` |
| `desktop/src/enterprise.css` | 删除 `.acc-header*`、`.acc-conn*`、`.acc-tab*`、`.acc-empty*` 私有实现；节点 hover 去浮层投影、选中改内缩描边、补内缩焦点环；10px 字号回收为 11px；画布高度保证三层节点完整可见；1080px 堆叠补齐滚动与面板高度；新增 760px 时间线行重排 |
| `desktop/src/app/pages/AgentCommandCenterPage.test.tsx` | 新增 4 个用例：任务树与统计、Inspector 页签、画布方向键与 roving tabIndex、筛选空态、首载失败重试 |
| `docs/design/UI-09-AUDIT.md` | 本报告 |

### 行为变化

- 连接状态从自造边框胶囊改为语义 Chip，并在读屏中播报“实时 / 重连中 / 未连接”。
- 顶部切换任务时画布显示加载态，不再短暂展示上一个任务树的旧节点。
- 后台 5 秒轮询失败不会把已展示的任务树替换成错误态；只有手动切换或首载失败才显示 `ErrorState`。
- 画布 Tab 只停在当前选中节点，方向键在拓扑内移动并同步选中与焦点。
- 时间线筛选不再是伪页签，读屏可以识别“已按下”的筛选条件。
- 筛选结果为空时给出“显示全部”恢复动作，而不是只有一行说明。

### 验收

| 项 | 结果 |
| --- | --- |
| Desktop TypeScript | `tsc --noEmit` 通过 |
| Desktop 单元测试 | 49 个文件、340 个用例全部通过 |
| Desktop Build | `vite build` 通过；仅有既有的 chunk 体积提示 |
| 明暗截图 | 7 张，位于 `docs/design/audit/2026-12-05-ui09/`（本地产物，不入库） |
| 键盘 / 焦点 | 真实浏览器 Tab 到画布节点时 `:focus-visible` 为 true，计算样式为 2px 品牌色实线；方向键与 Inspector 页签由单元测试覆盖 |
| 响应式 | 1440 三层节点完整可见；1024 单列堆叠并可滚动，时间线行在 760px 断点重排 |
| 浏览器错误 | 截图脚本无 `pageerror` 与 console error |

## 遗留问题

1. 共享 `Tabs` 仍未建立 `aria-controls` / `aria-labelledby` 双向关联；本批只补 `role="tabpanel"` 与面板标签。
2. 画布节点双击打开详情没有键盘等价操作；键盘用户可从 Inspector 底部“打开完整运行”进入。
3. 画布节点使用固定 216×96 尺寸，超长 Agent 名与任务描述依赖省略号截断。
4. 时间线筛选仍在前端对已累积事件做过滤，筛选条件不持久化。
5. 视觉回归仍靠人工截图，未接入自动化像素对比。

## 明确不做

- 不改后端 API、请求路径、事件 sequence 续订与拓扑分层算法。
- 不引入 react-flow 等画布依赖；不实现节点拖拽/连线编辑。
- 不重写四区布局，不改变指挥中心的专业工作区信息密度。
- 不把画布节点强行改成 DataTable 或共享 Button；卡片按钮结构保留。
- 不合并 Desktop 与 Web 的 React 实现。
