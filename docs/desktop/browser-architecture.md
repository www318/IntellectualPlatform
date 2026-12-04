# IPX Browser Workspace 架构审计

本文对 `desktop/src-tauri/src/browser/` 现有实现做架构审计，并记录 Browser Workspace 各层的职责边界、状态模型、事件模型、持久化格式、Agent 契约、安全机制与已知缺口。

审计基线：8 个 Rust 模块、34 个 Tauri 命令、4 个 Agent 设备工具、独立原生子 WebView、多标签、会话恢复、下载、语义快照与审批令牌。本文档不重写稳定实现，只在原有分层上补齐一致性、安全与恢复能力。

## 1. 分层与模块职责

| 层 | 位置 | 职责 | 不负责 |
| --- | --- | --- | --- |
| Workspace UI | `desktop/src/app/pages/workspace/*`、`desktop/src/browser.ts` | 标签栏、工具栏、内部页面、布局同步 | 不直接创建/销毁 WebView，不执行网页脚本 |
| Command 层 | `browser/commands.rs` | React 与 Agent 的唯一入口，参数校验、线程调度 | 不持有业务状态机 |
| Runtime 核心 | `browser/core.rs` | 标签生命周期、WebView 管理、导航编排、动作编排 | 不做持久化格式细节、不定义安全策略 |
| 事件路由 | `browser/events.rs` | 统一事件模型、导航代际校验、事件序列 | 不接触 WebView API |
| 安全策略 | `browser/url_policy.rs` | User/Agent 双策略、私网/元数据拦截、URL 规范化 | 不执行导航 |
| 页面理解 | `browser/snapshot.rs` | 语义快照、元素引用、TTL、敏感字段剔除 | 不执行动作 |
| 动作引擎 | `browser/actions.rs`、`browser/risk.rs` | 可执行性校验、动作哈希、审批令牌、风险分级 | 不解析页面、不直接锁定标签 |
| 持久化 | `browser/store.rs` | 版本化 JSON Store、备份、校验和、恢复 | 不执行业务动作 |
| 下载 | `browser/downloads.rs`、`browser/store.rs` | 文件名安全、路径保护、状态机 | 不决定页面权限 |

分层约束：

- UI 只通过 Tauri 命令访问浏览器；不接触 WebView 句柄。
- Agent 只通过 `execute_agent_tool` 访问浏览器；不能提交任意 JavaScript。
- WebView 事件统一进入 `events`，由 `core` 应用状态变更后再广播给前端。
- 存储层只做数据编解码与落盘，不感知标签运行态。

## 2. 状态模型

业务状态与原生资源严格分离：

```rust
pub struct BrowserTab {          // 可序列化，React 可见
    pub id: String,
    pub url: String,
    pub title: String,
    pub loading: bool,
    pub can_go_back: bool,
    pub can_go_forward: bool,
    pub is_active: bool,
    pub is_pinned: bool,
    pub created_at: i64,
}

pub struct TabRuntime {          // 仅 Rust 内存，不进入持久化
    pub meta: BrowserTab,
    pub webview: Option<Webview>,      // 原生句柄
    pub history: Vec<String>,
    pub index: isize,
    pub generation: u64,               // 页面代际
    pub navigation_id: String,         // 当前导航 ID
    pub pending_url: Option<String>,   // 在途导航目标
    pub last_started_url: String,      // 最近一次 Started 的地址
    pub recent_starts: VecDeque<String>,
    pub event_sequence: u64,
    pub actor: Actor,                  // User / Agent
    pub pending_history: Option<isize>,
    pub bounds: (f64, f64, f64, f64),
}
```

`BrowserManager` 持有 `tabs: Vec<TabRuntime>`、`active`、`closed`、`store`、`snapshots`、`approvals`、`downloads_dir` 与 `panel_visible`。WebView 句柄永不进入 `StoredTab` / JSON。

## 3. WebView 生命周期

创建：

```
create_tab → 分配 TabId → 状态入 tabs（webview=None）
          → navigate/ensure_webview → add_child(隐藏) → 计算矩形 → show
```

- 每个标签一个 `WebviewBuilder`，label 为 `ws-browser-{tab_id}`。
- 先以隐藏态创建，拿到真实矩形后再显示，避免占位矩形盖住工具栏。
- `panel_visible=false` 时原生视图保持隐藏；Agent 仍可通过快照与动作访问页面。

关闭：

```
close_tab → 保存会话 → 失效该标签快照 → 取出 Webview
          → 移出运行时 → 选择下一个标签 → close()
```

- `webview.close()` 在管理器锁之外调用，避免事件回调重入时互等。
- 关闭标签会同时清理该标签的所有快照与待处理动作依据（快照失效后动作必然被拒）。

崩溃：Wry 未提供统一的崩溃回调。当前实现保留明确状态位（`TabRuntime::crashed`）与恢复入口：崩溃后该标签的快照被失效，Agent 动作会因为快照/导航代际不匹配被拒绝；用户可通过关闭标签或重新导航恢复。平台级崩溃事件验证属于跨平台验收缺口。

## 4. 事件模型

统一事件枚举（`browser/events.rs`）：

```rust
pub enum BrowserEvent {
    NavigationStarted { url: String },
    NavigationCompleted { url: String },
    TitleChanged { navigation_id: String, url: String, title: String },
    LoadingChanged { loading: bool },
}
```

每个已应用事件都会推进 `event_sequence`，并写入时间戳与标签身份。WebView 事件没有原生 `navigation_id`，因此路由层使用「最近启动地址队列」做代际判定：

```
事件到达 → 定位标签 → 校验事件属于当前导航代际 → 应用状态 → 广播前端
```

- `NavigationStarted`：若地址不属于在途/最近导航，则开启新导航（新 `navigation_id`、`generation+1`），并继承该标签的 `Actor`。
- `NavigationCompleted`：只接受与 `pending_url` / `last_started_url` 一致的事件；若指向更早启动过的地址（已不在最新导航），判定为旧导航迟到事件并丢弃，避免旧页面覆盖新地址。未知地址按服务器重定向最终地址接受，但标记 `url_confirmed=false`（待确认），由前端 `browser_sync_url` 轮询到一致的 `location.href` 后转正；无法归属的事件不会伪装成可信导航。
- `TitleChanged`：必须同时匹配 `navigation_id` 与当前 URL，否则丢弃。
- 导航开始/完成时失效该标签快照，旧快照不能再执行动作。

竞态测试覆盖「A 未完成时开始 B，A 的完成事件迟到」与「旧标题回调覆盖新页面」两类场景。

## 5. Tauri 命令

当前 34 个命令，按职责分组：

- 标签：`browser_state`、`browser_create_tab`、`browser_ensure_tab`、`browser_activate_tab`、`browser_close_tab`、`browser_reopen_tab`、`browser_close_all`、`browser_reorder_tab`、`browser_toggle_pin`
- 导航：`browser_open`、`browser_navigate`、`browser_back`、`browser_forward`、`browser_reload`、`browser_stop`、`browser_sync_url`、`browser_check`
- 视图：`browser_set_bounds`、`browser_hide`、`browser_show`、`browser_devtools`
- 数据：`browser_history`、`browser_history_delete`、`browser_history_clear`、`browser_bookmarks`、`browser_bookmark_add`、`browser_bookmark_remove`
- 下载：`browser_downloads`、`browser_download_cancel`、`browser_download_retry`
- 设置与审计：`browser_settings`、`browser_settings_save`、`browser_audit`
- Agent：`browser_snapshot`、`browser_approval_grant`

前端事件：`browser-state`（标签快照）、`browser-downloads`、`browser-audit`、`browser-blocked`。

## 6. 持久化格式

单文件 `browser-store.json`（位于 Tauri app config 目录，`0600`）。为兼容并发与崩溃，写入采用带信封的版本化格式：

```json
{
  "schemaVersion": 1,
  "revision": 25,
  "updatedAt": 1796371200000,
  "checksum": "9f1c...",
  "data": {
    "tabs": [], "activeTabId": "t1", "history": [], "bookmarks": [],
    "downloads": [], "settings": {}, "audit": []
  }
}
```

写入流程：

```
更新内存 → 序列化 data → 计算校验和 → 备份当前文件为 browser-store.previous.json
        → 写临时文件 → fsync → 原子 rename → revision+1
```

读取流程：

```
读取主文件 → 解析信封 → 校验 checksum → 反序列化 data
          ├─ 失败：读取 previous 备份
          ├─ 仍失败：返回默认值并打印错误（不静默覆盖有效文件）
          └─ 无信封：按旧版扁平结构迁移，下次写入自动升级
```

说明：当前仍保持单文件（而非拆分为 session/history/bookmarks/…），以便与现有命令层保持一致；`BrowserStore` 内的分区字段与拆分文件一一对应，未来替换 SQLite 或拆分文件不影响命令与 Agent 契约。`updatedAt` 使用 epoch 毫秒，与仓库其他时间字段保持一致。

## 7. 下载设计

状态机：

```
created → starting → downloading → completed
                                ├→ failed
                                └→ cancelRequested → cancelled
```

- 原生下载（Native Download）：由 WebView 触发，`on_download` 拦截，先预留冲突安全的目标路径；原生下载没有进度回调，进度按文件体积读取。
- 受控 HTTP 下载（Managed HTTP Download）：用于重试与需要真实取消/进度的场景，流式写入 `*.part`，完成后原子 rename，失败/取消删除临时文件。重试复用原 URL；不复制认证头，避免改变原始会话语义（Cookie/Authorization 依赖站点，当前不伪造）。
- 取消：受控下载通过状态位在流循环中真正停止；原生下载无法可靠中止，记录 `cancelRequested` 并在 `Finished` 后转为 `cancelled`，UI 明确展示「取消请求中」，不伪造取消成功。
- 文件名安全：拒绝路径穿越、控制字符与保留字符，冲突时追加序号；目标目录固定为下载目录。

## 8. Agent 工具契约

四个工具保持不变（`additionalProperties=false`，兼容 V091 schema）：

| 工具 | 输入 | 语义 |
| --- | --- | --- |
| `browser_read_page` | 可选 `tab_id` | 生成新的语义快照 |
| `browser_navigate` | `url`、可选 `tab_id` | 受策略校验后导航 |
| `browser_click` | `snapshot_id`、`ref`、可选 `approval_id` | 校验后点击 |
| `browser_fill` | `snapshot_id`、`ref`、`text`、可选 `approval_id` | 校验后填写，≤4000 字节 |

快照绑定：

```
snapshot_id + tab_id + navigation_id + generation + ref_id + action_hash
```

执行前依次校验：快照存在 → 标签一致 → 导航代际一致 → 失效时间 → 元素属于该快照 → 元素仍可用/可编辑 → 风险分级 → 审批（如需要）。任一不满足即拒绝。

- 页面文本是非可信数据，不能提升为系统指令。
- 密码、hidden、file、token、OTP、CVV、卡号类字段不进入快照，并在 `omitted` 中计数。
- 网页不可见元素不作为可操作目标。

## 9. 安全机制

- URL 协议：仅 http/https；拒绝内嵌凭据与非标准协议。
- 双策略：用户导航保留本地地址能力；Agent 导航默认拒绝 loopback、私有网段、链路本地、云元数据地址，并在导航前做 DNS 解析校验（IPv4/IPv6）。每次重定向重新执行策略。
- 下载策略：Agent 控制的标签触发下载时同样走 Agent 策略。
- 动作：元素可见/可用/遮挡/稳定性检查、快照 TTL、动作哈希、一次性审批令牌（绑定标签、快照、代际、动作参数）。
- 风险：支付、删除等不可逆动作禁止 Agent 自动执行；提交订单、填写个人信息等高风险动作要求人工审批。
- IPC：远程页面不获得 Tauri IPC 权限；仅可信 React 外壳调用命令。
- 审计：导航、点击、填写、审批、下载结果写入本地审计（含 actor）。

已知限制：

- DNS rebinding 无法完全防御：策略在导航前解析并校验，但连接目标由系统解析器再次决定。同步的 `on_navigation` 回调中只能做字面 IP 校验，无法做 DNS 查询。
- Wry 页面加载事件不携带导航 ID，只能通过地址代际启发式识别迟到事件。
- 原生 WebKit 下载没有中止句柄，取消只能表达为「请求取消」。
- 合成 `click`/`input` 事件在 WebKit 中不是 trusted event，支付/上传等强校验场景必须由用户亲自完成。
- 真实 GUI E2E、Windows WebView2 与 Linux WebKitGTK 行为、代码签名无法在当前环境验证。

## 10. 当前缺口与后续阶段

| 阶段 | 状态 | 说明 |
| --- | --- | --- |
| BW-00 架构审计 | 完成 | 本文档 |
| BW-01 Core / Event Router | 完成 | 导航代际、事件序列、竞态测试 |
| BW-02 基础能力与 URL 安全 | 完成（跨平台待验证） | 双策略、DNS 校验；新窗口策略受 Wry 限制 |
| BW-03 持久化与下载 | 完成 | 版本化信封、备份恢复、下载状态机 |
| BW-04 Semantic Snapshot | 完成 | 导航绑定、敏感字段过滤；未使用原生 Accessibility Tree |
| BW-05 Action Engine | 完成 | 可执行性、审批绑定、风险分级、执行后重新读取 |
| BW-06 Browser Task Runtime | 阻塞 | 需要网关侧多步骤任务工具契约与产品决策；现有 4 个工具无 task 入口，不做不可用的空壳 |
| BW-07 UI | 部分完成 | 标签/工具栏/内部页/Agent 面板已有；任务面板与结构化结果依赖 BW-06 |
| BW-08 安全与审计 | 部分完成 | 审计有上限且未分级归档；关键事件不可静默丢弃尚待实现 |
| BW-09 GUI E2E | 阻塞 | 需要真实桌面 GUI 自动化环境 |
| BW-10 Release | 部分完成 | 本地构建与单元/组件测试可执行；签名与跨平台发布不在本环境 |

Browser Agent 2.0 的多步骤任务规划、跨标签采集与结构化结果提取依赖 BW-06 的工具契约，完成该契约后再落地 `agent/{planner,executor,scheduler,task,task_store,recovery,result}`，避免先写出无法被 Agent 调用的死代码。
