import type { ReactNode } from "react";

function DocSection({ index, id, title, children }: { index: number; id: string; title: string; children: ReactNode }) {
  return (
    <section className="doc-section" id={id}>
      <h2><span>{index}</span>{title}</h2>
      {children}
    </section>
  );
}

function DocTable({ headers, rows }: { headers: string[]; rows: ReactNode[][] }) {
  return (
    <div className="ep-table-wrap">
      <table className="ep-table">
        <thead>
          <tr>{headers.map((head) => <th key={head}>{head}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const CHAPTERS = [
  "架构总览",
  "三条生成路径",
  "工具池三层过滤",
  "父子运行与约束",
  "上下文与状态传递",
  "关键常量",
  "尚未实现的机制",
];

export function AgentInternalsPage() {
  return (
    <section className="view active" data-panel="agent-internals">
      <div className="page-head">
        <div>
          <h1>多 Agent 实现原理</h1>
          <p>委派路径、工具池过滤、父子运行与团队编排的真实实现，对应 services/agent_runtime 与 API 路由。</p>
        </div>
        <div className="actions">
          <a className="btn" href="#/app/teams">Agent 团队</a>
          <a className="btn" href="#/app/agent-board">Agent Board</a>
        </div>
      </div>
      <div className="doc-layout">
        <nav className="doc-index" aria-label="章节">
          <span>章节</span>
          <ol>{CHAPTERS.map((item) => <li key={item}>{item}</li>)}</ol>
          <small>核对于 2026-12-01，对应仓库当前实现。</small>
        </nav>
        <article className="doc-body">
          <DocSection index={1} id="agent-arch" title="架构总览">
            <p>多 Agent 能力由运行入口、委派路由、团队编排与工具策略四块拼成，没有独立的编排服务。</p>
            <DocTable
              headers={["模块", "源文件", "职责"]}
              rows={[
                ["运行入口", <><code>services/api/routers/agent.py</code> · <code>execute_agent_run()</code></>, "一次运行的状态机、工具策略、上下文构建与收尾"],
                ["委派路由", <><code>services/api/routers/delegation.py</code> · <code>delegate_to_agent()</code></>, "创建父子 Run、深度校验、受限执行、写审计"],
                ["团队编排", <><code>services/agent_runtime/team.py</code></>, "Supervisor 拆任务，按依赖层级并发执行子 Run"],
                ["工具策略", <><code>services/agent_runtime/tool_policy.py</code></>, "全局禁止、风险与审批钳制、Agent 白名单"],
                ["计划执行", <><code>services/agent_runtime/orchestrator.py</code> · <code>execute_plan()</code></>, "拓扑分层并行、依赖失败跳过、取消传播"],
                ["后台调度", <><code>services/autonomy/worker.py</code></>, <>领取到期 Agent 调度并调用 <code>/api/agent/runs</code></>],
                ["审计", <><code>agent_delegations</code> 表 + <code>audit()</code></>, "记录谁向哪个 Agent 委派了什么、耗时与终态"],
              ]}
            />
          </DocSection>

          <DocSection index={2} id="agent-paths" title="三条生成路径">
            <p>入口只有 <code>execute_agent_run()</code> 一个，下面是三条实际存在的创建路径。</p>
            <DocTable
              headers={["路径", "触发方式", "隔离方式"]}
              rows={[
                ["同步委派", <><code>POST /api/agents/&#123;parent_agent_id&#125;/delegate</code></>, <>子 Run 独立会话；<code>sandbox_profile=restricted</code>；默认 120 秒超时；父 Run 只收最终答案与引用</>],
                ["团队 Supervisor", <><code>services/agent_runtime/team.py</code></>, <>Supervisor 生成团队子任务，按依赖层级并发；<code>supervisor_run_id</code> 作为子 Run 的 <code>parent_run_id</code></>],
                ["定时后台", <>到期的 <code>agent_schedules</code></>, <>worker 领取后以独立 Run 执行，结果写回 <code>last_run_id</code> / <code>last_error</code></>],
              ]}
            />
            <p className="doc-meta">没有克隆父会话上下文的 Fork 路径，也没有进程级队友（tmux / iTerm2）。需要多个 Agent 协作时走团队编排。</p>
          </DocSection>

          <DocSection index={3} id="agent-tools" title="工具池三层过滤">
            <p>规划器看到的工具不是绑定关系的原样拷贝，而是按三层依次收窄的结果。</p>
            <pre className="doc-code">{`Agent 绑定的工具 (load_bound_tools)
  ↓ 第一层：子 Run 全局禁止   SUBRUN_DISALLOWED_TOOLS = {ask_user}
  ↓ 第二层：运行沙箱         apply_sandbox → 风险上限 + 排除需审批工具
  ↓ 第三层：Agent 白名单     allowed_tools（为空表示不限制）
最终工具池 → 规划器`}</pre>
            <DocTable
              headers={["层", "规则", "效果"]}
              rows={[
                ["全局禁止", <>受限子 Run 看不到 <code>ask_user</code></>, "子 Run 不会把父 Run 挂在等待用户回答上；澄清由父 Agent 发起"],
                ["运行沙箱", "风险上限默认 CRITICAL，受限子 Run 钳到 MEDIUM 并排除需审批工具", "委派不能把高风险动作洗成低风险子任务"],
                ["Agent 白名单", <><code>allowed_tools</code> 非空时取交集</>, "Agent 定义决定能力边界，策略只能再收紧"],
              ]}
            />
            <pre className="doc-code">{`policy = apply_sandbox(normalize_policy(...), profile)
bound_tools = filter_tools(
    load_bound_tools(db, tenant_id, agent_id),
    policy["allowed_tools"], policy["max_risk_level"],
    policy["exclude_approval_required"], policy.get("disallowed_tools"),
)`}</pre>
            <p className="doc-meta">只读模式会在沙箱之后再把风险上限压到 LOW；沙箱在执行时重新施加，所以改库里的策略行也无法给子 Run 提权。</p>
          </DocSection>

          <DocSection index={4} id="agent-lineage" title="父子运行与约束">
            <ul>
              <li><code>agent_runs</code> 上的 <code>parent_run_id</code>、<code>delegation_depth</code>、<code>sandbox_profile</code> 三个字段定义血缘与边界。</li>
              <li>数据库约束允许深度 0–4；运行时上限由 <code>IPX_MAX_DELEGATION_DEPTH</code> 控制，默认只允许一跳（编排 Agent → 专家 Agent）。</li>
              <li>超过深度上限的委派在创建子 Run 之前就返回 422，不会留下半条链路。</li>
              <li>子 Run 超时或失败时：子 Run 标记为 failed，父 Run 同步失败，委派记录写入 <code>error</code> 与 <code>duration_ms</code>。</li>
              <li>每次委派都会写 <code>agent.delegate.start</code> 与 <code>agent.delegate</code> 两条审计。</li>
            </ul>
          </DocSection>

          <DocSection index={5} id="agent-context" title="上下文与状态传递">
            <DocTable
              headers={["资源", "子 Run 的行为"]}
              rows={[
                ["会话", <>新建独立 <code>agent_conversations</code>，与父会话互不可见</>],
                ["上下文", <>由 <code>build_context()</code> 重新组装：租户规范、用户偏好与记忆、事实、技能、Web 指南</>],
                ["消息历史", "不继承父 Run 的历史；父 Run 只接收最终 answer 与 citations"],
                ["取消", "执行器轮询 Run 状态，父 Run 取消后子 Run 不再继续执行"],
                ["审计", <>父子两侧都能从 <code>agent_delegations</code> 追溯</>],
              ]}
            />
            <p className="doc-meta">这意味着子 Agent 的判断依据来自它自己的上下文，而不是父 Agent 的对话记忆；需要共享的信息必须写进委派问题里。</p>
          </DocSection>

          <DocSection index={6} id="agent-constants" title="关键常量">
            <DocTable
              headers={["常量", "值", "作用"]}
              rows={[
                [<code>MAX_DELEGATION_DEPTH</code>, "4", "数据库允许的最大委派深度"],
                [<code>IPX_MAX_DELEGATION_DEPTH</code>, "默认 1", "运行时实际生效的深度上限"],
                [<code>IPX_DELEGATION_TIMEOUT_SECONDS</code>, "默认 120", "单次委派的超时秒数"],
                [<code>SANDBOX_MAX_RISK</code>, "MEDIUM", "受限子 Run 的风险天花板"],
                [<code>SUBRUN_DISALLOWED_TOOLS</code>, "ask_user", "子 Run 永远看不到的工具"],
                [<code>agent_max_steps()</code>, "按 Agent 定义", "单次运行可规划的步数上限"],
              ]}
            />
          </DocSection>

          <DocSection index={7} id="agent-gaps" title="尚未实现的机制">
            <p>以下能力在参考实现里存在，IPX 尚未提供，因此页面不做展示：</p>
            <ul>
              <li>Fork 子 Agent：与父会话共享字节一致前缀以命中提示词缓存。</li>
              <li>异步后台子 Agent：创建后立即返回、完成后回调通知。</li>
              <li>进程级队友与邮箱通信（tmux / iTerm2 / 文件收件箱）。</li>
              <li>子 Agent 专属的三级记忆目录。</li>
            </ul>
          </DocSection>
        </article>
      </div>
    </section>
  );
}
