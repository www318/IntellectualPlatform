# E2E-07 HARNESS-03：真实 OS 级执行隔离（Linux / bubblewrap）

> 状态：Linux Provider 已交付并通过真实反证；macOS 保持 `unsupported`
>
> 基线：HEAD `ae8d7ef`（HARNESS-02），CI Run `47799179588`（12/12 success）
>
> 上游：[e2e-07-harness-02-isolation-supervisor.md](./e2e-07-harness-02-isolation-supervisor.md)
>
> 后续：HARNESS-04 双向 JSONL Tool Protocol、HARNESS-05 Controlled Tool Broker

## 1. 目标与边界

本阶段交付第一层安全边界：外部 Harness 进程的 **操作系统级执行隔离**。

它不负责工具授权：即使隔离 Provider 已经 ready，`controlled_tool_execution`
仍为 `false`，直到 HARNESS-05 的 Tool Broker、审批与生命周期控制完成。

明确不做：

- 不开放外部工具代理，不改变现有 `tool_call` fail-closed（502 +
  `tool_call.blocked`）与 ACP `cancelled`；
- 不重建 Tool Gateway，不修改 Desktop UI；
- 不把 `cwd` + 环境变量白名单当成沙箱；
- 不因为 `bwrap` 或 `sandbox-exec` 存在就标记 `verified`；
- 不伪造 `verified`，不在隔离失败后自动降级为 `unmanaged`；
- 不使用真实生产凭证做测试。

## 2. Phase 0：平台评估

| 环境 | bubblewrap | user namespace | 结论 |
| --- | --- | --- | --- |
| macOS 开发机 | 不可用 | 不适用 | 保持 `unsupported` |
| Ubuntu 24.04 + bwrap 0.9.0（非 root） | 可用 | 可用 | 本文反证环境 |
| GitHub Actions `ubuntu-latest` | CI 安装 | CI 显式放开 AppArmor 限制 | 专用 gate 步骤 |
| 嵌套容器 | 取决于 privileged / seccomp | 可能被禁止 | probe 失败即 `unsupported` |

关键结论：

- **命令存在 ≠ 隔离可用。** probe 会真实启动一个沙箱并逐项反证；
- **只支持 Linux。** macOS `sandbox-exec` 只能限制写，无法同时满足文件、网络、
  进程、凭证与资源五维契约，本阶段不交付 macOS Provider；
- **不宣称整棵进程树的 CPU/内存配额。** 当前使用 per-process rlimit，probe 通过
  `limits_scope="per_process"` 明确标注。

## 3. 实现位置

- [isolation_linux.py](../../services/agent_runtime/isolation_linux.py)：
  `LinuxBubblewrapProvider`、SandboxSpec → bwrap 参数、probe、生命周期
- [isolation.py](../../services/agent_runtime/isolation.py)：
  Provider 选择、`isolation_required()`、`limits_scope`
- [external.py](../../services/agent_runtime/external.py)：
  fail-closed 启动、总输出字节预算
- [harness_capabilities.py](../../services/agent_runtime/harness_capabilities.py)：
  隔离字段继续由 probe 驱动
- [test_linux_isolation_provider.py](../../tests/test_linux_isolation_provider.py)：
  命令构造单元测试 + 真实反证测试

## 4. LinuxBubblewrapProvider

### 4.1 命名空间与文件系统

```text
bwrap --unshare-all --die-with-parent --new-session
      --cap-drop ALL --clearenv
      --proc /proc --dev /dev
      --ro-bind /usr /usr --ro-bind /opt /opt
      --symlink usr/bin /bin ...
      --ro-bind /etc/ld.so.cache ...
      --bind <private>/tmp /tmp
      --bind <private>/home /home/ipx
      --ro-bind <workspace> <workspace>
      --chdir <workspace>
      --setenv PATH ... --setenv HOME /home/ipx --setenv TMPDIR /tmp
      /bin/bash -c 'ulimit -t ...; ulimit -v ...; ulimit -u ...; ulimit -n ...; exec "$@"'
```

文件系统策略：

| 路径 | 权限 | 说明 |
| --- | --- | --- |
| `/usr`、`/opt` | 只读 | 运行库与已安装 CLI |
| `/bin`、`/sbin`、`/lib*` | 只读 symlink | merged-/usr |
| `/etc/ld.so.cache`、`passwd`、`group`、`nsswitch.conf`、`localtime`、`hosts` | 只读单文件 | 运行所需元数据 |
| `/etc/alternatives`、`/etc/ssl/certs` | 只读 | 公开元数据/证书 |
| `/etc/shadow`、`/etc/ssl/private` | **不存在** | 凭证不可读 |
| 宿主 HOME、`~/.ssh`、`~/.config` | **不存在** | 不可见 |
| 其他项目目录、容器 socket、数据库 socket | **不存在** | 不可见 |
| Agent workspace | **只读** | 写操作必须走受控工具 |
| 私有 `/tmp`、`/home/ipx` | 可写 | 每次 Run 独立，Run 结束删除 |

可执行文件位于 `/usr`、`/opt` 或 workspace 之外且不在上述只读系统目录时：

- 允许对其所在目录做只读 bind；
- 位于 `/home`、`/root`、`/etc`、`/var`、`/run`、`/proc`、`/sys`、`/dev`
  时直接拒绝启动。

### 4.2 网络

`--unshare-all` 创建独立 network namespace，只有 `lo`，没有宿主路由。

- 宿主数据库、内部服务、Unix socket 均不可达；
- 公网不可达；
- **因此外部 Harness 不能自行调用模型。** 模型通信必须由后续 HARNESS-04/05
  的受控代理或明确授权的出口解决，不为了兼容而开放全部网络。

### 4.3 进程与凭证

- 独立 PID namespace，看不到宿主进程；
- `--die-with-parent` + `--new-session`：Supervisor 死亡或 terminate 时，
  namespace init 退出，整棵树被内核回收；
- 双 fork + `setsid` 的逃逸子进程同样被回收（反证测试覆盖）；
- `--clearenv`：只注入 `PATH/LANG/LC_ALL/LC_CTYPE/TZ`、`IPX_*` 与固定
  `HOME=/home/ipx`、`TMPDIR=/tmp`；
- `--cap-drop ALL`：不保留 Linux capability。

### 4.4 资源限制

| 维度 | 机制 | 作用域 |
| --- | --- | --- |
| CPU 时间 | `ulimit -t`（RLIMIT_CPU） | 单进程 |
| 地址空间 | `ulimit -v`（RLIMIT_AS） | 单进程 |
| 进程数 | `ulimit -u`（RLIMIT_NPROC） | 同一 UID（非 root 生效） |
| 打开文件 | `ulimit -n` | 单进程 |
| 墙钟超时 | Supervisor `timeout_seconds` | 整个 Run |
| stdout/stderr 总量 | Supervisor `max_output_bytes` | 整个 Run |

限制说明：

- 这些是 **per-process** rlimit，不是 cgroup v2 的整树聚合配额；probe 的
  `limits_scope` 明确为 `per_process`；
- cgroup v2 委托在普通部署与 GitHub runner 上通常不可写，本阶段不宣称支持；
- stdout/stderr 洪泛由平台读取端统一计数并终止进程，不依赖沙箱内部自觉。

## 5. Probe：真实自检，而不是查命令

`probe()` 在目标平台真实启动一次沙箱，并运行 Python 反证脚本：

1. `HOME` 必须是 `/home/ipx`；
2. workspace 内写文件必须失败；
3. workspace 之外的宿主文件必须不可见；
4. `1.1.1.1:80` 连接必须失败；
5. `/proc` 中 PID 数量必须很小（PID namespace）；
6. `RLIMIT_CPU / RLIMIT_AS / RLIMIT_NPROC` 必须等于配置值；
7. 环境变量必须是允许集合的子集。

任一项失败 → `supported=false`，原因写入 `failure_reason`。

通过时：

```json
{
  "provider": "bubblewrap",
  "supported": true,
  "ready": true,
  "filesystem": true,
  "network": true,
  "process": true,
  "credentials": true,
  "resource_limits": true,
  "limits_scope": "per_process",
  "source": "server:isolation:bubblewrap:0.9.0:per_process_limits"
}
```

探测结果缓存 300 秒（`IPX_ISOLATION_PROBE_TTL_SECONDS`），绑定当前
`sys.platform`、内核 release 与 bubblewrap 路径；环境变化后会重新探测，
不会无限期复用旧结果。

## 6. Fail-closed 策略

每个外部 Harness 的配置新增：

```json
{
  "execution_isolation": "compat",
  "max_output_bytes": 67108864
}
```

| 模式 | 行为 |
| --- | --- |
| `compat`（默认，兼容旧记录） | 有 ready Provider 就隔离运行；没有则以 `unmanaged` 运行，能力层保持 `unsupported`。仅适用于管理员明确信任的兼容场景 |
| `required` | 没有 ready Provider 时**拒绝启动**；Provider 启动失败时直接失败，不降级 |

部署级强制开关：`IPX_HARNESS_REQUIRE_ISOLATION=1`，对所有外部 Harness 生效。

约束：

- Provider 只能由服务端选择（`IPX_HARNESS_ISOLATION_PROVIDER`），
  Harness config 中的 `sandbox_args` / `bwrap_args` / `isolation_provider`
  会被拒绝或丢弃；
- `execution_isolation=required` 且无 Provider → `ExternalHarnessError`，
  Run 失败，不会创建进程；
- `probe.ready=true` 但 `spawn` 失败 → 直接报错，不回退 `unmanaged`；
- 全局 kill switch 继续有效，`controlled_tool_execution` 仍为 `false`。

## 7. 反证测试矩阵

真实测试（Linux + bubblewrap，非 root）：

| 测试 | 预期 | 结果 |
| --- | --- | --- |
| 读取 workspace 内授权文件 | 成功 | pass |
| 写私有 `/tmp` | 成功 | pass |
| 写 workspace | 拒绝（EROFS） | pass |
| 宿主 HOME / 标记文件 | 不可见 | pass |
| `/etc/shadow` | 不存在 | pass |
| workspace 内 symlink 指向宿主文件 | 读取失败 | pass |
| 公网 `1.1.1.1:80` | 拒绝 | pass |
| 宿主 `127.0.0.1:5432` | 拒绝 | pass |
| 双 fork + setsid 子进程 | terminate 后不存活 | pass |
| CPU 超额（`ulimit -t 1`） | SIGKILL / SIGXCPU | pass |
| 内存超额（`ulimit -v 256M`） | MemoryError | pass |
| fork bomb（`ulimit -u 16`，非 root） | EAGAIN 阻断 | pass |
| Provider 启动失败 | 不降级 | pass |
| 伪造 Provider 能力 | 不解锁工具 | pass |
| stdout 洪泛 | 超限终止 | pass |
| stderr 洪泛 | 超限终止 | pass |

单元测试（无需 bubblewrap）：

- bwrap 参数包含 `--unshare-all / --die-with-parent / --cap-drop ALL / --clearenv`；
- workspace 只以 `--ro-bind` 出现，绝不 `--bind` 可写；
- 宿主 `HOME`、`SSH_AUTH_SOCK`、`AWS_*` 不进入沙箱；
- `/home/...` 可执行文件被拒绝；
- 客户端提交的沙箱参数被丢弃；
- `execution_isolation` / `max_output_bytes` 非法值 422。

## 8. macOS 可行性（结论：暂不支持）

`sandbox-exec` / Seatbelt 可以限制写路径，但：

- Apple 已将其标记为 deprecated，行为随系统版本变化；
- 默认 `(allow default)` 下读、网络、进程创建不受限；
- 要满足五维契约需要同时覆盖网络、PID、凭证与资源配额，当前没有可靠、
  可反证的组合；
- 仅“命令存在”不构成 `ready`。

因此 macOS 保持 `unsupported`，不写 `verified`。后续如需支持，必须单独提供
可重复的 Seatbelt 策略 + 网络/进程/凭证/资源反证，并接受同样的 gate。

## 9. CI

`contracts-and-python` 新增真实隔离 gate：

```yaml
- run: sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0 || true
- run: sudo apt-get update && sudo apt-get install -y bubblewrap
- run: python -m pytest tests/test_linux_isolation_provider.py -q
  env:
    IPX_REQUIRE_LINUX_ISOLATION_TESTS: '1'
```

设置 `IPX_REQUIRE_LINUX_ISOLATION_TESTS=1` 后：

- 非 Linux / 无 bubblewrap / probe 未就绪 → **测试直接失败**，不允许静默跳过；
- 只有真实隔离反证通过，CI 才会绿。

普通单元测试在 macOS 上跳过真实隔离部分，但仍会校验命令构造与 fail-closed。

本地验证记录：

```text
Ubuntu 24.04 + bubblewrap 0.9.0（非 root 容器）
  tests/test_linux_isolation_provider.py -k real    6 passed
macOS 开发机（真实隔离跳过）
  隔离 + Harness 相关回归                            76 passed, 6 skipped
  scripts/validate_contracts.py                      18 schemas / 2 OpenAPI / 1 AsyncAPI / 2 proto
  scripts/export_openapi.py --check                  up to date
```

GitHub Actions 通过 `IPX_REQUIRE_LINUX_ISOLATION_TESTS=1` 把真实隔离变成硬门禁：
bubblewrap 不可用或任意反证失败都会让 CI 失败，而不是静默跳过。

## 10. 已知空白（必须保持 `unsupported` / `false`）

- 无 cgroup v2 整树 CPU/内存/PID 配额，只有 per-process rlimit；
- 无 seccomp 系统调用过滤；
- 无 macOS Provider；
- 隔离 Harness 无法自行访问网络（包括模型供应商）；
- 宿主机路径白名单之外的可执行文件会被拒绝，需要把运行时安装到
  `/usr` / `/opt`；
- `controlled_tool_execution` 仍为 `false`。

## 11. 下一步

HARNESS-04：双向 JSONL Tool Protocol；
HARNESS-05：Controlled Tool Broker（审批、Files Scope、预算、生命周期）。

只有在 Tool Broker 完成并通过验收后，才讨论打开 `controlled_tool_execution`。
在那之前，隔离只降低“外部进程自行作恶”的能力，不授权任何工具。
