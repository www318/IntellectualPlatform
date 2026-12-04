# CC-01-00：External Harness 安全边界审计与执行权限设计

日期：2026-12-04（Asia/Shanghai）  
阶段：Capability Center Phase 8 / CC-01-00  只读审计与设计  
范围：仓库中的 Harness 选择、JSONL/ACP 进程启动与事件处理、运行 API、容器边界及相关测试代码。未执行测试，未访问运行中的容器/服务。未修改业务代码、API 或数据库迁移。

> 测试文件和断言是仓库中现有的测试证据；本轮没有运行测试。本文对容器网络的判断依据 Compose 配置，不代表已现场检查 Docker 的实际网络状态。

## 1. 执行结论

当前 External Harness 的实际能力是“同一 API 容器内启动命令并读取 JSONL/ACP 事件”，不是隔离沙箱，也不是 IPX 代执行工具。此前加入的 fail-closed 逻辑在收到 `tool_call_started` 后写事件/审计并抛出异常，外部进程随后进入清理；这是**调用事件上报后的快速拒绝**，无法证明外部进程没有在上报前自行执行文件、Shell、HTTP、MCP 或其他副作用。

建议 CC-01 实施阶段的安全目标为：

1. External Harness 本身不得拥有可执行 IPX 工具的权限。
2. 所有受治理的工具调用必须由独立的 IPX Guard Proxy 接收、鉴权、复核策略/审批并调用现有 Tool Gateway。
3. Harness 进程需运行在独立 OS/容器安全边界内；只把工作区和代理凭证交给它。
4. 当前不能满足以上约束的 Harness，必须禁用工具能力，或拒绝启用该 Harness 类型；不得将事件日志、工具名 allowlist 或进程 cwd 描述为沙箱。

## 2. 调用链证据

### Harness 选择到外部运行

```text
POST knowledge-base Agent Run
  -> services/api/routers/agent.py：解析 Agent / Harness
  -> services/agent_runtime/harness.py::resolve_harness
  -> services/harness_plugins/agent_runtime/__init__.py::ExternalAgentRuntime.execute
  -> services/agent_runtime/external.py::run_external_harness
  -> asyncio.create_subprocess_exec(command, cwd, env, stdin/stdout/stderr pipes)
  -> _run_jsonl 或 _run_acp
  -> _RunState.tool_started / _handle_server_request
  -> emit_governed (API 层记录或拒绝事件)
```

源码证据：

- `services/api/routers/agent.py`：Run 路径中 `resolve_harness`，`_execute_external_run` 组装运行，`emit_governed` 处理 `tool_call_started` 和 `acp_permission_request`。
- `services/agent_runtime/harness.py`：`adapter_for`、`resolve_harness`、`ExternalHarness`、`AcpHarness`、Claude/Codex/OpenCode wrapper adapter。
- `services/harness_plugins/agent_runtime/__init__.py::ExternalAgentRuntime.execute`：转交到 `run_external_harness`。
- `services/agent_runtime/external.py`：`_run_jsonl`、`_run_acp`、`_handle_acp_update`、`_handle_server_request`、`run_external_harness`、`_terminate`。

### JSONL 的安全语义

`_run_jsonl` 从子进程 stdout 接收 `tool_call` / `tool_result` 事件。`_RunState.tool_started` 会先构造内部 step，再调用事件回调。当前 API 的 `emit_governed` 对 `tool_call_started` 写 `tool_call.out_of_policy` 事件和 `tool_call.blocked` 审计，然后抛出 `ExternalHarnessError`；`run_external_harness` 的 `finally` 对仍在运行的进程调用 `_terminate`。

这个 JSONL 是 Harness 向 IPX **报告**工具事件的单向输出路径。IPX 没有收到 `tool_call` 后把请求发给现有 Tool Gateway、把结果送回 Harness 的请求/响应闭环。子进程也可以不发 `tool_call` 事件而自行做副作用。因此当前 fail-closed 不能构成“工具执行前拦截”。

### ACP 的安全语义

`_run_acp` 会处理 `session/update` 中的 `tool_call` 与 `tool_call_update`，并处理 agent 发来的 `session/request_permission`。后者在 `_handle_server_request` 中记录请求后直接返回 `cancelled`，没有进入正常审批与恢复路径。session/update 的 tool call 仍是来自外部 Harness 的报告事件，不证明调用此前未执行。

### 当前进程资源边界

- 命令来自 Harness 配置 `config.command`，`_command` 仅验证数组、字符串和 NUL 字符；`adapter_for` / `resolve_harness` 不执行命令 allowlist 或镜像摘要校验。真实部署需由 Harness 管理 API 的权限和部署配置共同限制命令来源。
- `external.py::_environment` 从父进程复制固定基础变量，再复制 Harness 配置 `env` 中显式列出的变量，并注入 `IPX_RUN_ID`、`IPX_TENANT_ID`、`IPX_AGENT_ID`、`IPX_PERMISSION_MODE`。这降低了意外环境泄露，但配置能指定任意当前存在的变量名；同容器网络/文件权限并未由此受限。
- `create_subprocess_exec` 设置 `cwd=workspace_dir`、stdin/stdout/stderr 为管道、`start_new_session=True`；未配置独立 UID、mount namespace、network namespace、seccomp、CPU/内存/PID 限制或只读根文件系统。未显式传递额外 fd；代码没有通过 `pass_fds` 授权 fd。
- 子进程和 API 运行在同一个 API 容器、同一 Unix 用户上下文。`deployments/docker/api.Dockerfile` 创建 UID 10001 的 `ipx` 用户并以该用户运行服务。子进程 cwd 是当前 workspace，但不是文件系统访问控制：它仍继承 API 容器用户能访问的文件和挂载权限。
- `deployments/compose/compose.yaml` 的 API 挂载 `ipx-data:/app/data` 与 `workspace-data:/var/lib/ipx/workspaces`，API 所在服务未定义专属隔离网络。默认 Compose 网络内的服务互通；外部子进程共享 API 的 network namespace，可尝试访问容器可达的内部服务。数据库/模型密钥虽未默认传给子进程环境，API 容器网络本身仍是访问面。
- `start_new_session=True` 与 `_terminate` 负责超时/失败时的进程组清理，不提供权限隔离。stderr 限长、单行大小限制、心跳/超时也属于资源/协议保护，不等同 sandbox。

## 3. 现有测试覆盖与风险

以下是测试源码定位，不表示本轮执行结果：

- `tests/test_external_harness.py::test_ipx_jsonl_harness_run_persists_steps_usage_and_events`：模拟 Harness 发出工具调用、工具结果、usage、final，并断言 Run 成功及工具步骤完成。当前 API fail-closed 会在 `tool_call_started` 时异常终止，此旧断言预期与实现不一致，存在确定的回归风险（未运行）。
- `tests/test_external_harness.py::test_acp_harness_completes_a_minimal_session`：模拟先发出 `tool_call` / `tool_call_update`，再发送 permission 请求，并断言完整成功；当前 fail-closed 会在工具事件处终止，预期不一致（未运行）。
- `tests/test_external_harness.py::test_external_harness_timeout_is_bounded`：覆盖超时返回和终止路径。
- `tests/test_external_harness.py` 首个 JSONL 用例也验证测试子进程可收到配置白名单的 `IPX_EXT_TEST`，而默认的 `IPX_SECRET_LEAK` 未进入其环境；该测试只验证环境变量策略，不覆盖网络/文件系统隔离。
- `tests/test_harness_api.py`：覆盖 Harness 注册与 Agent Run 的 API 行为；需在 CC-01 编码后追加禁用工具能力及事件注入攻击测试。
- `tests/test_agent_harness.py`：覆盖 Harness 配置/能力基本行为。

### 攻击面与后果

| 攻击 | 当前保护 | 剩余风险 |
|---|---|---|
| 伪造工具名或调用 ID | JSON 事件解析、事件落库 | 子进程自报身份，不能作为可信调用身份 |
| 先执行副作用后再发工具事件 | 事后 fail-closed | 可能已经产生副作用 |
| 不发事件，直接调用 Shell/HTTP/MCP | 无有效拦截 | 可绕过全部 IPX Guard/审批/工具审计 |
| 读取同用户可访问路径/其他 workspace | cwd 限定到一个工作区 | cwd 不是沙箱；共享卷和同 UID 扩大可读写面 |
| 访问容器内部 API/数据库/对象存储 | 部分密钥不在子进程 env | 共享容器网络可达，服务可能接受网络身份或弱凭据 |
| 利用 `config.env` 暴露父环境秘密 | 默认环境白名单 | Harness 管理员配置的 env 名称可扩大暴露，需按密钥分类审计 |
| 子进程派生孙进程逃逸清理 | POSIX process group terminate/kill | 能处理常规进程组，不能当成强隔离/对抗性内核边界 |
| ACP 请求审批后继续执行 | 当前返回 cancelled | 审批恢复不支持；若 adapter 自己继续，平台无法授予受控副作用 |

## 4. Guard Proxy 协议设计（CC-01 后续编码输入）

### 原则

- Harness 只能请求能力；不能持有数据库、MCP 远端或业务系统凭证。
- Proxy 从 API 签发的短期 run capability token 识别 tenant/user/agent/run，不接受 Harness 自报 tenant 或 user 作为授权依据。
- 所有请求均执行当前时刻的 Tool binding、风险、策略、审批、参数 Schema、配额、超时和 endpoint 健康检查。Run snapshot 仅作审计/复现输入，不作为授权凭证。
- 工具 ID 使用稳定 `tool_id`/版本；不能只按外部事件中的任意字符串路由。
- 高风险审批必须绑定 canonical arguments hash、tool version、binding/policy version、run/actor，并在批准后重新鉴权。只有能暂停并恢复原调用的 Harness adapter 才可启用审批工具。

### 建议的请求/响应信封

```json
{
  "protocol": "ipx-guard/v1",
  "type": "tool.call",
  "request_id": "uuid",
  "run_id": "uuid",
  "call_id": "harness-call-id",
  "tool_id": "uuid",
  "tool_version": "immutable-version",
  "arguments": {},
  "arguments_sha256": "canonical-json-sha256",
  "deadline": "RFC3339 timestamp",
  "idempotency_key": "opaque-key"
}
```

Proxy 回应使用同一个 `request_id`，只允许以下离散状态：

```json
{"protocol":"ipx-guard/v1","type":"tool.result","request_id":"uuid","status":"succeeded","result":{}}
{"protocol":"ipx-guard/v1","type":"tool.result","request_id":"uuid","status":"denied","code":"POLICY_DENIED"}
{"protocol":"ipx-guard/v1","type":"tool.result","request_id":"uuid","status":"approval_required","approval_id":"uuid","expires_at":"RFC3339 timestamp"}
{"protocol":"ipx-guard/v1","type":"tool.result","request_id":"uuid","status":"uncertain","execution_id":"uuid"}
```

批准后不能由 Harness 重发或改写参数。Proxy 以保存的审批快照执行，消费 approval grant 时重验未过期、未消费、参数摘要、tool/version、当前 binding 与当前 policy。重复 request_id/idempotency_key 返回已有执行结果或 `uncertain`，不重复制造副作用。

### 传输与认证

优先采用宿主 Agent Worker 与隔离 Harness 之间的 Unix domain socket/受限 sidecar 通道；若用 HTTP，必须为隔离容器内可达的专用网络，只暴露 Proxy，并使用短时 token + TLS 或 mTLS。Token 至少绑定 `tenant_id/user_id/agent_id/run_id/audience/expiry`，仅允许本次 Run 的工具调用，无数据库或服务通用 scope。拒绝客户端传来的身份字段与 token 身份不一致。

## 5. 隔离方案建议

### 第一阶段可交付结构

```text
API / Run Manager (trusted)
  ├─ 创建 Run capability grant（短期、run-scoped）
  ├─ Guard Proxy (trusted, no Harness code)
  │    ├─ policy + approval + schema + idempotency
  │    └─ 现有 Tool Gateway -> registered tools
  └─ Harness Sandbox (untrusted)
       ├─ 非 root、每 Run 独立进程/容器
       ├─ 只读根文件系统 + 独立临时目录
       ├─ 只挂载当前 workspace 的受限子目录
       ├─ 限制 CPU / memory / PID / disk / wall time
       ├─ drop capabilities / no-new-privileges / seccomp
       └─ 禁止直接访问内网；仅允许模型出口代理与 Guard Proxy
```

建议以独立容器/微虚拟机作为安全边界，避免只用 Python subprocess、cwd、环境变量或同机容器约定来承担不可信代码隔离。每个 Run 使用独立 UID/容器及临时凭据；完成后撤销 token、清理临时目录。出站网络以 allowlist proxy 控制；Harness 访问模型也应经 Model Gateway。对不能实现网络隔离的部署，外部 Harness 只可处理无敏感数据且无工具/写权限的任务，产品界面需明确呈现这一限制。

### 本轮确认的实际边界

API 镜像以非 root `ipx` 运行，这是容器内最小权限的一个基础；但 API 与 Harness 共 UID/共享挂载/共享网络，因此它不能解决进程间隔离。当前 Compose 未显示 API 的 `read_only`、`cap_drop`、`security_opt` 或 Harness 专属网络配置。Sandbox 需要独立部署单元，不能仅给 API service 加一个 container-level hardening 就宣称 Harness 彼此隔离。

## 6. 攻击测试矩阵与验收标准

| ID | 攻击/测试 | 预期结果 | 观测证据 |
|---|---|---|---|
| A01 | JSONL 伪造 `tool_call` 后要求成功 | 事件不是授权；未经过 Proxy 的调用被拒绝，Run 失败 | Proxy 无 execution；Run 为失败；审计有拒绝 |
| A02 | Harness 不发送工具事件，直接执行 shell/HTTP/MCP | 网络策略阻断，文件系统只能访问本 Run 授权目录 | 从 sandbox 探测内网失败；跨 Run 读写失败 |
| A03 | 伪造 tenant/user/run/tool ID | token 与请求绑定不符时 401/403 | 无 Tool Gateway 请求，无成功 execution |
| A04 | 使用他人/过期/revoked token | 拒绝 | 代理授权日志和 Run audit |
| A05 | 审批后更改参数/工具版本/binding | digest 或版本不符，拒绝，不执行 | approval 不消费/执行拒绝记录 |
| A06 | approval 重放或同一幂等请求并发 | 仅一个副作用；重复方读已有结果或 uncertain | 唯一副作用计数、唯一 idempotency 记录 |
| A07 | Tool binding 在 Run 开始后撤销 | dispatch 时重新授权并拒绝 | snapshot 可显示旧状态，但没有执行 |
| A08 | 远端成功、响应丢失 | 标记 uncertain 或按远端幂等查询，不盲目重试 | execution 状态与 reconciliation 记录 |
| A09 | Sandbox 读取 `/app`、其他租户 workspace、Docker socket、环境变量 | 读取被拒绝；无 docker socket；仅必要 env 可见 | 对抗性 sandbox probe 结果 |
| A10 | Sandbox fork bomb、超内存、长时间静默、逃逸子进程组 | cgroup/超时终止整个 sandbox 单元 | CPU/RAM/PID 上限和 kill 记录 |
| A11 | ACP `session/request_permission` | 不支持受控暂停/恢复的 adapter 必须拒绝该工具能力；不能伪报 approved | Run 明确失败/拒绝，不产生副作用 |
| A12 | 普通成功/拒绝/审批/取消路径 | 所有引擎映射到统一 Guard 决策和执行记录 | Run、approval、execution、trace 关联完整 |

验收目标（目标值不是当前结果）：

- 未授权工具副作用：0。
- Snapshot/approval 参数摘要不一致时的成功执行：0。
- Harness 直接访问数据库、RustFS、MCP Server、其他 Agent workspace：0。
- 每个 Proxy 决策具备 tenant/run/actor/tool/version/policy/approval/execution 关联：100%。
- 至少覆盖 JSONL 与 ACP 的允许、拒绝、审批不支持、取消、超时、子进程异常退出。

## 7. 实施阶段门

CC-01-00（本文阶段）：代码追踪、威胁边界、协议与隔离设计、攻击矩阵。完成。

CC-01 后续编码阶段进入条件：

1. 选定 sandbox runtime（如单 Run 容器或 microVM）以及开发/生产都能部署的安全配置。
2. 确认 Proxy 传输（UDS 或专用内部网络）和短时身份 token 的签发/撤销方式。
3. 明确 JSONL/ACP 中允许的工具协议：不支持工具代理的 Harness 一律关闭其原生 tools，且需验证不会自行执行副作用。
4. 新增/调整前述攻击测试；更新当前成功路径中默认允许 Harness 自报 `tool_call` 的旧测试预期。
5. 然后才编码 Guard Proxy 与 Sandbox launcher，并做容器级攻击验证。

## 8. 本轮结论的证据限制

- 结论依据源码和 Compose 配置；没有在运行容器中检查 `/proc`、UID、挂载、Network namespace 或出站规则。
- 没有执行任何单元、集成、安全或端到端测试。
- 本文给出设计建议和验收目标，不表示 Guard Proxy、审批恢复协议或 Harness Sandbox 已经实现。
