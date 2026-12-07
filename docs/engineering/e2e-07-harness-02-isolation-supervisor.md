# E2E-07 HARNESS-02：Execution Isolation 与 Sandbox Supervisor

> 状态：已完成（HARNESS-02，抽象与 Supervisor）
>
> 基线：HEAD `2f240ca`（HARNESS-01）
>
> 上游：[e2e-07-harness-01-capability-contract.md](./e2e-07-harness-01-capability-contract.md)
>
> 后续：HARNESS-03 真实 OS 隔离 Provider、HARNESS-05 Tool Broker 授权

## 1. 目标与边界

本阶段交付外部 Harness 的**第一层边界**：执行隔离。

它回答的问题是：

> 一个外部进程在没有向平台请求任何工具的情况下，自己能读到什么、写到什么、
> 连到哪里、能起多少子进程、能消耗多少资源？

它与第二层 Tool Broker 授权（HARNESS-05）互相独立：

```text
外部 Harness 进程
  ├─ 第一层 Execution Isolation（本阶段）
  │    文件系统 / 网络 / 进程 / 凭证 / CPU·内存·输出
  └─ 第二层 Authorization（HARNESS-05）
       工具经由 IPX，复用审批 / Files Scope / Worktree / 预算
```

本阶段明确不做：

- 不执行外部工具，不打开 `controlled_tool_execution`；
- 不修改现有 fail-closed：`tool_call` 仍 502 + `tool_call.blocked` 审计，
  ACP `session/request_permission` 仍回 `cancelled`；
- 不重写 Harness Adapter，不建立第二套 Tool Gateway；
- 不降低审批与 Files Scope；
- **不把 `cwd` 与环境变量白名单当成沙箱**；
- 不因为 `sandbox-exec` / `bubblewrap` 命令存在就标记 `verified`；
- 不引入容器、虚拟机或大型中间件。

本阶段的成功标准不是“已经有沙箱”，而是：

> 隔离能力有一个可插拔、可探测、可反证的边界；在没有真实 Provider 时，
> 平台如实报告 `unsupported`，任何依赖隔离的能力保持关闭。

## 2. 实现位置

- [isolation.py](../../services/agent_runtime/isolation.py)：Provider 协议、
  `UnsupportedIsolationProvider`、`SandboxSupervisor`、进程组终止
- [external.py](../../services/agent_runtime/external.py)：所有 spawn / terminate
  统一经过 Supervisor
- [harness_capabilities.py](../../services/agent_runtime/harness_capabilities.py)：
  `verify_capabilities()` 的隔离字段改由 Supervisor probe 驱动
- [test_isolation_supervisor.py](../../tests/test_isolation_supervisor.py)：反证测试

## 3. Provider 契约

```python
class IsolationProvider(Protocol):
    name: str

    def probe(self) -> IsolationProbe: ...
    async def prepare(self, spec: SandboxSpec) -> Any: ...
    async def spawn(self, prepared, command, *, stdin, stdout, stderr, limit): ...
    async def inspect(self, handle: SandboxHandle) -> dict: ...
    async def terminate(self, handle: SandboxHandle) -> None: ...
    async def cleanup(self, handle: SandboxHandle) -> None: ...
```

`IsolationProbe` 必须逐项回答五个维度，而不是一个笼统的 `sandbox=true`：

| 字段 | 含义 |
| --- | --- |
| `filesystem` | 进程无法读写 Agent workspace 之外的路径 |
| `network` | 默认禁止外连，只有显式放行的目标可达 |
| `process` | 子进程无法逃逸，也不能在终止后存活 |
| `credentials` | 宿主密钥不可达，而不仅是未注入 |
| `resource_limits` | CPU、内存、PID 数与输出有硬上限 |

派生规则：

```text
ready = supported ∧ filesystem ∧ network ∧ process ∧ credentials ∧ resource_limits
```

`supported=true` 但任一维度为 `false` 时，`probe_isolation()` 会把它规范化为
`supported=false`，并在 `reason` 中列出缺失维度。**部分实现不能解锁任何能力。**

`SandboxSpec` 携带 `workspace_dir`、环境变量与 `IsolationLimits`
（`cpu_seconds` / `memory_mb` / `max_processes` / `max_output_bytes`）。
限制只由 Provider 强制；`unmanaged` 模式不声称强制执行这些限制。

## 4. 默认 Provider：UnsupportedIsolationProvider

当前部署唯一注册的 Provider 是 `unsupported`：

```json
{
  "provider": "unsupported",
  "supported": false,
  "ready": false,
  "filesystem": false,
  "network": false,
  "process": false,
  "credentials": false,
  "resource_limits": false,
  "source": "server:isolation_probe",
  "reason": "当前部署未启用可验证的隔离 Provider；工作目录与环境变量白名单不构成文件/网络/进程/凭证隔离（HARNESS-03 真实 OS 隔离尚未交付）"
}
```

选择规则（`IPX_HARNESS_ISOLATION_PROVIDER`）：

| 值 | 结果 |
| --- | --- |
| 未设置 / `auto` | `UnsupportedIsolationProvider` |
| `unsupported` / `none` | `UnsupportedIsolationProvider` |
| 未知名称（如 `firejail`） | `UnsupportedIsolationProvider`，原因中注明未知 Provider |

探测本身失败（Provider 抛异常或返回无效对象）也会被转换为
`supported=false`，不会让 API 500，也不会被解释为“可用”。

## 5. Sandbox Supervisor

`SandboxSupervisor` 拥有一次 Run 的进程生命周期，只有两种模式：

| 模式 | 条件 | 行为 |
| --- | --- | --- |
| `isolated` | `probe.ready == true` | `prepare → spawn → inspect → terminate → cleanup` 全部交给 Provider |
| `unmanaged` | 没有就绪 Provider | 保持历史行为：workspace 作为 `cwd`、环境变量白名单、`start_new_session=True`、进程组 SIGTERM/SIGKILL |

两者都通过同一个入口创建与回收进程：

```python
supervisor = SandboxSupervisor(workspace_dir=..., env=...)
handle = await supervisor.spawn(command, limit=LINE_LIMIT)
...
await supervisor.terminate(handle)
await supervisor.cleanup(handle)   # 幂等
```

`status()` 会如实返回 `mode`、`isolated`、`limits` 与完整 probe 结果。
`unmanaged` 明确表示“没有隔离”，不会被渲染成已启用沙箱。

## 6. 与外部 Harness 的接线

[external.py](../../services/agent_runtime/external.py) 的 `run_external_harness()`
不再直接调用 `asyncio.create_subprocess_exec`：

- spawn 统一走 `SandboxSupervisor.spawn()`；
- 超时 / 异常 / 正常结束后的终止统一走 `supervisor.terminate()`；
- 终止后统一 `supervisor.cleanup()`（幂等）。

保持不变：

- `ipx-jsonl` 与 ACP 的线上协议、事件与错误语义；
- 超时、心跳、单行 2 MiB 限制；
- 进程组终止（先 SIGTERM，3 秒后 SIGKILL）；
- 环境变量白名单与 workspace `cwd`；
- 第一次 `tool_call` 即终止（502 + `tool_call.blocked` 审计）；
- ACP `session/request_permission` 仍回 `cancelled`。

也就是说：**Supervisor 接管的是生命周期，不是授权**。没有 Provider 时，
外部 Harness 仍可完成纯消息运行，但工具能力依旧不可用。

## 7. Verified 能力的来源

`verify_capabilities()` 对外部 Harness 的隔离字段现在来自
`probe_isolation()`，而不是写死：

```text
filesystem_isolation  = probe.filesystem
network_isolation     = probe.network
process_isolation     = probe.process
credential_isolation  = probe.credentials
resource_limits       = probe.resource_limits
verification_status   = "verified" if probe.ready else "unsupported"
verification_source   = probe.source
failure_reason        = "" if probe.ready else probe.reason
```

- 只有 `probe.ready` 才可能写入 `true`；
- 部分就绪的 Provider 会让全部隔离字段保持 `false`，状态为 `unsupported`；
- `tool_request_proxy` 仍恒为 `false`，直到 HARNESS-05 交付；
- Native Harness 继续由 `server:adapter_registry` 标记为 `verified`，行为不变。

因此 `controlled_tool_execution` 仍需要同时满足声明、隔离、租户策略、Run 授权、
Harness 启用与 kill switch，任一缺失即 fail-closed。

## 8. 反证测试

新增 `tests/test_isolation_supervisor.py`（12 项）：

1. `UnsupportedIsolationProvider` 五个维度全为 false；
2. 未知 Provider 名称 fail-closed 并说明原因；
3. probe 抛异常被转换为 `unsupported`；
4. 部分就绪 Provider 被规范化为 `supported=false` / `ready=false`；
5. 完整 probe 才驱动 `verified` 与隔离字段；
6. 部分隔离（缺资源限制）不能解锁工具代理；
7. 默认部署仍为 `unsupported`，`tool_request_proxy=false`；
8. Supervisor 完整生命周期顺序与参数（prepare / spawn / inspect / terminate / cleanup）；
9. 无 Provider 时 `status()` 如实报告 `unmanaged`；
10. spawn 失败不被吞掉；
11. `unmanaged` 模式真实拉起并终止进程组；
12. `run_external_harness()` 的 spawn 确实经过 Supervisor。

本地验证：

```text
tests/test_isolation_supervisor.py                    12 passed
tests/test_harness_capability_contract.py
tests/test_external_harness.py
tests/test_harness_api.py
tests/test_harnesses.py
tests/test_harness_contracts.py
tests/test_agent_harness.py                           50 passed
```

## 9. 仍未交付

以下是**必须显式承认**的空白：

- 没有真实 OS 级隔离：Linux 的 bubblewrap、macOS 的 `sandbox-exec`、
  Windows 的 Job Object 都尚未接入；
- 没有用文件/网络/进程反证测试证明任何沙箱，因此
  `verification_status` 不可能为 `verified`；
- `unmanaged` 模式只是历史行为，不是安全边界；
- 宿主机到 CI 的环境差异（macOS 开发、Linux CI）未解决；
- Tool Broker 授权（HARNESS-05）尚未实现。

## 10. 下一步

HARNESS-03 才能引入真实 Provider。进入条件：

1. 选定目标平台（优先 Linux CI 的 bubblewrap，macOS 另行评估）；
2. Provider 必须自带反证测试：
   - 写 workspace 之外的路径失败；
   - 外连目标被拒绝；
   - 子进程不能逃逸、终止后不残留；
   - 环境中的宿主密钥不可读；
   - CPU / 内存 / PID / 输出上限生效；
3. 任何一项无法在 CI 稳定复现，就保持 `supported=false`，不得伪造 `verified`；
4. Provider 通过后，才允许 `probe.ready=true`，并重新评估 HARNESS-05 的
   `controlled_tool_execution` 开启条件。
