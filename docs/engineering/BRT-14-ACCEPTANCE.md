# BRT-14 Online Browser Runtime Full Lifecycle Acceptance

状态：**BRT-14C BLOCKED（BRT-14B 尚有上下文与快照门禁；有状态 Browser 未启用）**  
审计日期：2026-12-09（Asia/Shanghai）  
基线：本地 HEAD `4cbb83b`（BRT-13）

## Phase 0：现有能力与边界

- `services/agent_runtime/fix_loop.py` 将 FAIL verdict 确定性映射为 `fix → regression` 两个串行任务，不调用 LLM 分解。
- `POST /api/teams/{team_id}/fix-loops` 校验 QA 身份、终态和 Evidence Artifact 归属；verdict 内容按 Artifact SHA256 核对。
- `parse_verdict` 拒绝非法 JSON、非法 PASS/FAIL 值、缺少失败摘要和全 PASS；限制指令长度及最多 12 个 FAIL 项。
- V151 将 QA Run / Verdict Artifact / Version / Generation 建立数据库唯一 claim；不同 `run_id` 的重复请求返回既有 Team Run。
- 当前入口按 `agent_runs` 的 tenant、user、project、task 查找源 Run；未见强制校验源 Run 是 Browser QA 成员所执行、已成功终结，或 verdict 内引用证据的归属与版本。
- Team Run 继承源 Run 的 project/task；此入口未显式传递 workspace/repository，也未把回归证据绑定到 Coder 修复后的代码快照。需在线验证 Team 层实际解析与隔离行为。
- `regression` 指令要求创建新浏览器任务和新 `qa-verdict`，但当前入口未实施机器可验证的“新证据对应修复后版本”检查。该项是生产可用门槛。

上述后四项是**待验证风险**，不代表已证实的越权或错误 PASS。

## 在线验收进度

| 阶段 | 状态 | 当前证据 |
| --- | --- | --- |
| BRT-13 本地基线 | 已确认 | `git log` 的 HEAD 为 `4cbb83b` |
| 独立测试租户、设备、仓库及 Web 应用 | 未开始 | BRT-14C 未启动 |
| 真实 Browser QA FAIL 与证据 | 未开始 | 缺少在线设备与运行栈 |
| Fix Loop、Coder 修复、真实回归 | 未开始 | 依赖完整 workspace 与 snapshot 门禁 |
| 安全反证、受控交付、经验验证 | 未开始 | 依赖前序在线阶段 |
| 清理与残留检查 | 未开始 | 尚未创建 BRT-14 资源 |
| GitHub Actions 12/12 | 当前基线未通过门槛 | 最近成功运行对应 SHA `5aa798a…`，不是本地 `4cbb83b`；远端 API 查询 `4cbb83b` 返回 422 |

环境进展：本机 Docker daemon 28.5.1 可用；Compose 的 PostgreSQL、identity、API、edge、device-gateway 均健康。Flyway 已应用 V151。真实设备 `30d84f38-bc81-4349-9ba6-8d3d7bf26ff2` 已连接，但当前登记能力是本地文件与 Git 工具，Browser Task provider 可用性仍待验证。

Browser Runtime 首次构建暴露两项确定缺陷：Moli 安装到 `/root/.local/bin` 后，原 Dockerfile 无法找到 `moli`；把可执行文件安装到 `/usr/local/bin` 后又发现缺少 `libfontconfig.so.1`。已在 `deployments/docker/browser-runtime.Dockerfile` 修复安装路径与 `libfontconfig1` 依赖；重建中的 Moli 1.1.31 版本检查已通过。

Playwright ARM64 wheel 初次下载传输损坏，独立重下哈希与 `uv.lock` 一致；镜像随后完整构建，Moli 1.1.31 健康检查及无状态抓取通过。有状态 Session 仍关闭，未执行 Stateful Browser Smoke。

Workspace Binding 接口进度：Fix Loop 请求现要求两个独立、ready 的 Worktree，分别供 Coder 和 Regression QA 使用；服务端验证二者与成功 QA 源 Run 的 Project/Task/Device/Repository/Workspace 一致，并拒绝复用源 QA Worktree。OpenAPI 已导出。当前尚无真实 Fix Loop 端到端验证这些 Worktree 的分配和 Files Scope 执行。

V151 核验：本机 Flyway schema 为 151；`browser_fix_loop_claims` 两个唯一约束存在，RLS 与 FORCE RLS 开启。`tests/unit/test_fix_loop.py` 使用真实 PostgreSQL fixture，13 passed。业务并发、事务中断恢复仍未实测；Fix Loop Workspace/Worktree 与 Build/Application/Browser Evidence 快照血缘仍未完成。

CI 核对：远端最近一次 [IPX CI](https://github.com/www318/IntellectualPlatform/actions/runs/47831771434) 的 12 个 job 全部成功，但 head SHA 是 `5aa798ad777b522c448c333d75d1e1f19c9c3e3e`。远端提交 API 对本地 BRT-13 HEAD `4cbb83b` 返回 `No commit found for SHA`，故不能把该 CI 结果用于本次验收。

## 生产可用判定

**保持关闭。** 必须取得真实在线设备、真实浏览器操作、FAIL verdict、确定性 Fix Loop、实际代码修复、修复版本上的新回归证据、安全反证、审计、清理及 CI 12/12 成功的完整记录后，才能重新评估。
