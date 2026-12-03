# Pegasus 如何借鉴 herdr-core

本文把 herdr-core（命令 `hc`）的终端运行时设计映射到 Pegasus。herdr-core 的核心是把 PTY 和程序生命周期放进独立常驻服务：用户离开界面后程序继续跑，稍后可以只读查看或重新接管；Agent 可以启动子 Agent 并收取回报；多台机器的终端可统一列出；运行状态由程序通过开放协议报告；GUI、CLI 与手机端复用同一 API。Pegasus 已有终端、工作区、运行事件和 Agent 编排，但进程生命周期仍跟随桌面应用，适合先借鉴“本机后台终端服务 + 可接管会话”。

## 先看 Pegasus 已有什么

| Pegasus 当前能力 | 代码入口 | 与 herdr-core 的差别 |
| --- | --- | --- |
| xterm.js 终端界面 | `desktop/src/terminal.ts` | 可显示和恢复本地 PTY 输出；状态存在当前前端会话 |
| Rust PTY 管理 | `desktop/src-tauri/src/terminal.rs` | Tauri `TerminalState` 持有 PTY；应用退出时 `close_all()` 会停止子进程 |
| 输出续接 | `terminal_list`、序号与有界 scrollback | 支持 WebView 重载后恢复仍存活的进程，不能跨宿主进程退出恢复 |
| Agent 任务记录 | `services/api/execution_events.py` | 服务端持久化运行事件，可断点续订；与本机 PTY 缺少统一会话生命周期 |
| Agent 计划与委派 | `services/agent_runtime/orchestrator.py`、团队编排 | 有服务端多工具/Agent 编排；未必拥有本机终端子 Agent 的父子生命周期与收件箱语义 |
| 本地设备通道 | `desktop/runtime/`、`services/device_gateway/` | 设备主动连网关、执行经授权的本地工具；适合承载统一本机运行时控制面 |

最大差距不是终端渲染，而是 PTY 所有者。当前 Tauri 管理进程并在桌面应用退出时杀掉会话。herdr-core 则由独立 Core 持有 PTY，CLI、GUI 等只作为客户端连接。

## 借鉴优先级

### P0：把长任务从窗口生命周期中解耦

新增一个用户级本机后台服务（例如 `ipx-desktop-core`），由它持有 PTY、子进程、会话元数据和有限滚屏缓存。Tauri UI 通过本机 IPC 连接它，Tauri 关闭只断开客户端，不杀进程。桌面重新打开时枚举活动会话、读取输出游标之后的增量，并重新 attach。

建议一期只支持本机运行，不必立即重写现有终端。可先将现有 `terminal.rs` 的 PTY 生命周期迁至服务进程，同时保留 xterm.js；让 Tauri 命令从“创建/保存 PTY”变为“代理请求/事件”。系统服务启动方式可按平台选 launch agent / systemd user service / Windows 用户级服务，设置页展示服务健康状态、重启与诊断。

明确区分三种停止动作：

- **分离窗口**：客户端断开，程序继续运行。
- **停止任务**：向目标进程发送中断，等待宽限期后终止进程组或 Windows Job Object。
- **关闭 Core**：按产品策略保留或终止会话；不要把 UI 关闭隐式等同于停止任务。

进程崩溃后不要自动重新执行原命令。可以恢复一个空 shell，并提供上次输出快照；任务重跑必须由用户或 Agent 显式发起。分别说明“客户端重连”“Core 重启恢复会话元数据”“程序本身仍存活”，这三者是不同能力。

### P1：让运行 Agent 可以委派本机终端任务

将“在工作区启动命令/Agent”建模成明确的本地工具能力，并保留现有审批门、工作区路径边界、设备授权和审计。每个终端记录 `terminal_id`、租户/用户/设备、工作区、工作树、父 Agent Run、子任务 ID、启动者、创建时间、退出码与状态。

父 Agent 应能：创建子终端并传递结构化任务指令；后台继续执行其他步骤；等待子任务进入终态或等待人工；读取有界输出/摘要；向子任务追加指令；收到完成、阻塞、失败或需要用户处理的通知。终端输出不应无限塞回父模型上下文，提供最近行、摘要、退出码、工件引用等受预算约束的回报。

父子关系要设最大深度、每个父任务的子任务数、运行时限、输出字节数和总费用预算。父任务取消时默认取消子任务；只有经过显式授权的守护任务才能脱离父任务继续运行。给只读审查子 Agent 分配只读工作树；写操作使用独立 Git Worktree，并在返回父任务前展示 Diff 与检查结果。

### P1：PTY 与运行事件关联

本机 Core 的 PTY 事件与 IPX 运行事件应通过稳定的 `run_id` / `terminal_id` 关联。界面可以同时展示模型规划事件和真实终端输出，但两者的状态来源要分开：Agent Run 的 `waiting_approval` 来自 IPX；命令的退出码来自 PTY；是否需要人工处理可以来自 Agent 或状态协议。

事件建议有 `terminal.created`、`terminal.output_available`、`terminal.exited`、`terminal.attached`、`terminal.detached`、`terminal.status_changed`。大块输出以序号游标流式读取，不要逐个持久化每个字节块；持久化生命周期、有限摘要、退出码和必要检查点。恢复 UI 时先订阅事件，再读快照与游标，去重补齐并发期间产生的输出。

### P2：结构化 Agent 状态协议

herdr-core 用 OSC 7501 让终端内程序报告 working、done、blocked、error 等状态，Core 不解析屏幕文字，也不识别特定 Agent 品牌。Pegasus 可以实现轻量兼容或自有 JSON/IPC 等价协议，至少报告 `state`、`app`、`task_id`、可选 `detail` 与时间戳。由 PTY 主进程解析专用控制序列，不把该状态当成普通文本渲染给用户。

这类状态信号只用于展示与调度提示，不能代替可信运行状态：用户通过 CLI 输出 `done` 并不能证明测试通过，也不能改变服务端审批、授权或执行结果。无法报告状态的程序显示 `unknown`，不要从终端屏幕文本猜测。

### P3：开放本机 API 与多机器

先定义稳定的本机 Core API，再让 Tauri、CLI、测试工具共同消费。可借鉴 OpenRPC + JSON Schema、版本协商、事件流和游标语义；为连接、枚举、启动、输入、resize、读取输出、attach、detach、停止、状态订阅分别定义请求和错误码。客户端必须容忍未知新增字段。

当本机体验稳定后，再评估远程机器。herdr-core 通过 SSH 把远端终端纳入统一列表；Pegasus 更适合把设备通道扩展为远程执行代理，但需额外处理设备离线、密钥轮换、租户授权、网络断开时的任务所有权、远端工作区身份与审计。远程接入必须显式选择目标机器，不能把本机命令悄悄迁移到服务器执行。

## 推荐目标架构

```mermaid
flowchart LR
  ui[Pegasus Tauri UI] --> localApi[本机 Core IPC API]
  cli[Pegasus CLI / Agent] --> localApi
  mobile[手机客户端] --> gateway[IPX Gateway]
  gateway --> deviceRuntime[本机设备运行时]
  deviceRuntime --> localApi
  localApi --> sessionMgr[会话与 PTY 管理]
  sessionMgr --> pty[PTY 与进程监督]
  pty --> programs[Shell / 测试 / Coding Agent]
  programs --> status[OSC 7501 或结构化状态协议]
  status --> sessionMgr
  sessionMgr --> eventBus[有界事件流与输出游标]
  eventBus --> ui
  eventBus --> cli
  sessionMgr --> audit[本地审计与会话元数据]
  gateway --> runEvents[IPX 持久化 Run Events]
  runEvents --> ui
```

建议本地 Core 是 PTY 唯一所有者。Gateway 的设备通道负责远程授权、调用和审计；具体终端控制 API 按用途决定通过本机 IPC 或设备通道转发，避免两个组件同时管理同一个 PTY。Tauri 是客户端，可在退出或升级后重新连接。

## 一期实施切片

1. **会话契约**：定义会话状态机、terminal_id、命令退出结果、输出游标、attach/detach/stop 语义和错误码。
2. **本机 Core**：把 PTY 所有权从 Tauri 迁出，提供本机受限 IPC；加客户端身份校验、单用户会话 ACL、请求大小上限与 idle 策略。
3. **可恢复 UI**：启动时订阅、枚举、读取快照、按序号补输出；关闭窗口时只 detach；手动停止时显式 kill。
4. **Agent 委派**：Agent 可以创建受审批和预算限制的后台终端任务、轮询/等待状态并读取有限结果。
5. **状态协议与子任务**：支持结构化状态、父子层级、等待通知、取消传播和 Git Worktree 隔离。
6. **远端机器**：仅在本机 Core 达到稳定生命周期和权限验收后规划。

## 安全与产品边界

- Pegasus 目前的终端 shell 使用当前用户权限，工作目录虽从授权工作区启动，但 shell 可以 `cd` 到其他目录。后台常驻会让这种能力更持久，因此要在 UI 清楚展示命令、工作区、用户和存活时长，并保留现有审计；若需要真正目录隔离，应增加 OS sandbox，而不能只靠 cwd。
- Tauri WebView 或其他本机进程可否连接 Core 是安全边界。使用仅当前用户可读写的 Unix socket 权限、Windows named pipe ACL、随机会话令牌或等价身份验证；不得监听未认证的公网 TCP。
- attach 权限与执行权限分开：只读观察、发送输入、停止进程可以采用不同能力，Agent 写入 PTY 必须经授权策略。
- 终端缓冲可能含密钥、命令历史、客户数据。设置有界保留时间和大小；默认只存在用户本机，诊断上传需用户主动选择与脱敏。
- 子进程清理应按进程组、Job Object 或平台等价机制管理，兼顾 SIGTERM/控制台中断与超时强杀。不得只杀 shell 父进程而留下子孙进程。
- 父子 Agent 的消息、任务结果和终端输出都视作不可信数据，不能覆盖系统策略或审批规则。

## 不建议照搬的部分

- 不需要因为 herdr-core 用 Rust 就替换 Pegasus 技术栈；Pegasus 的 Tauri + Rust PTY 已经具备合适起点。
- 不要先做 SSH 多机，把长进程稳定留在本机并能断开/重连是更可控的一期。
- 不要依赖 OSC 状态来判断任务成功；退出码、测试报告、审批记录和验证事件才是可信结果。
- 不要让 Agent 继承整套终端权限后自由启动任意后台命令。命令范围、资源预算、工作树和父子生命周期必须由宿主约束。
- 不要把无限期运行作为默认。分别设置前台会话、后台任务与用户明确标记的守护任务的保留策略。

## 验收清单

- [ ] 关闭并重新打开 Pegasus 后，先前后台会话仍能被发现并 attach。
- [ ] 只关闭终端面板或 WebView 不会终止后台程序。
- [ ] 显式停止任务会终止整组子进程并记录退出状态。
- [ ] Core 意外退出后不会自动重跑原命令；恢复行为和丢失输出范围可解释。
- [ ] 输出快照与实时事件按游标无丢失、无重复衔接，缓存大小和保留时间有上限。
- [ ] 用户可区分 detach、stop、Core restart 和 Agent Run cancel。
- [ ] Agent 启动终端受审批、工作区、Worktree、并发、时限、输出与费用限制。
- [ ] 父任务取消和子任务退出能正确传播；超时、阻塞和需要用户处理可见。
- [ ] 未实现状态协议的程序显示 unknown；OSC/状态文本不被当作验证结果。
- [ ] Unix socket / named pipe 的非授权客户端无法读取输出或向 PTY 写入。
- [ ] macOS、Windows、Linux 分别验证关窗、休眠、升级、崩溃恢复与进程组清理。

## 参考资料

- herdr-core 产品说明：https://herdr.dev/core/
- herdr-core GitHub 与 README：https://github.com/herdrdev/herdr-core
- Pegasus PTY 管理：`desktop/src-tauri/src/terminal.rs`
- Pegasus 终端 UI：`desktop/src/terminal.ts`
- Pegasus 本地运行时：`docs/desktop-local-runtime.md`
- Pegasus Agent 事件：`services/api/execution_events.py`
