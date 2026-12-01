/** 深入原理页：把 IPX 真实的多 Agent 与记忆实现摊开给用户看。
 *
 * 两页都是静态文档视图：内容只描述已经落地的代码，不写规划中的能力。
 * 数字、文件路径与常量必须和 services/ 下的实现保持一致，改动实现时同步这里。
 */

function section(index: number, id: string, title: string, body: string): string {
  return `<section class="doc-section" id="${id}">
    <h2><span>${index}</span>${title}</h2>
    ${body}
  </section>`;
}

function table(headers: string[], rows: string[][]): string {
  return `<div class="ep-table-wrap"><table class="ep-table">
    <thead><tr>${headers.map((head) => `<th>${head}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody>
  </table></div>`;
}

function code(text: string): string {
  return `<pre class="doc-code">${text}</pre>`;
}

function docPage(options: {
  title: string;
  lead: string;
  actions: string;
  index: string[];
  sections: string[];
}): string {
  return `<div class="page-head">
      <div>
        <h1>${options.title}</h1>
        <p>${options.lead}</p>
      </div>
      <div class="actions">${options.actions}</div>
    </div>
    <div class="doc-layout">
      <nav class="doc-index" aria-label="章节">
        <span>章节</span>
        <ol>${options.index.map((item) => `<li>${item}</li>`).join("")}</ol>
        <small>核对于 2026-12-01，对应仓库当前实现。</small>
      </nav>
      <article class="doc-body">${options.sections.join("")}</article>
    </div>`;
}

export function renderAgentInternals(): string {
  return docPage({
    title: "多 Agent 实现原理",
    lead: "委派路径、工具池过滤、父子运行与团队编排的真实实现，对应 services/agent_runtime 与 API 路由。",
    actions: `<a class="btn" href="#/app/teams">Agent 团队</a>
      <a class="btn" href="#/app/agent-board">Agent Board</a>`,
    index: [
      "架构总览",
      "三条生成路径",
      "工具池三层过滤",
      "父子运行与约束",
      "上下文与状态传递",
      "关键常量",
      "尚未实现的机制",
    ],
    sections: [
      section(1, "agent-arch", "架构总览", `
        <p>多 Agent 能力由运行入口、委派路由、团队编排与工具策略四块拼成，没有独立的编排服务。</p>
        ${table(["模块", "源文件", "职责"], [
          ["运行入口", "<code>services/api/routers/agent.py</code> · <code>execute_agent_run()</code>", "一次运行的状态机、工具策略、上下文构建与收尾"],
          ["委派路由", "<code>services/api/routers/delegation.py</code> · <code>delegate_to_agent()</code>", "创建父子 Run、深度校验、受限执行、写审计"],
          ["团队编排", "<code>services/agent_runtime/team.py</code>", "Supervisor 拆任务，按依赖层级并发执行子 Run"],
          ["工具策略", "<code>services/agent_runtime/tool_policy.py</code>", "全局禁止、风险与审批钳制、Agent 白名单"],
          ["计划执行", "<code>services/agent_runtime/orchestrator.py</code> · <code>execute_plan()</code>", "拓扑分层并行、依赖失败跳过、取消传播"],
          ["后台调度", "<code>services/autonomy/worker.py</code>", "领取到期 Agent 调度并调用 <code>/api/agent/runs</code>"],
          ["审计", "<code>agent_delegations</code> 表 + <code>audit()</code>", "记录谁向哪个 Agent 委派了什么、耗时与终态"],
        ])}`),
      section(2, "agent-paths", "三条生成路径", `
        <p>入口只有 <code>execute_agent_run()</code> 一个，下面是三条实际存在的创建路径。</p>
        ${table(["路径", "触发方式", "隔离方式"], [
          ["同步委派", "<code>POST /api/agents/{parent_agent_id}/delegate</code>", "子 Run 独立会话；<code>sandbox_profile=restricted</code>；默认 120 秒超时；父 Run 只收最终答案与引用"],
          ["团队 Supervisor", "<code>services/agent_runtime/team.py</code>", "Supervisor 生成团队子任务，按依赖层级并发；<code>supervisor_run_id</code> 作为子 Run 的 <code>parent_run_id</code>"],
          ["定时后台", "到期的 <code>agent_schedules</code>", "worker 领取后以独立 Run 执行，结果写回 <code>last_run_id</code> / <code>last_error</code>"],
        ])}
        <p class="doc-meta">没有克隆父会话上下文的 Fork 路径，也没有进程级队友（tmux / iTerm2）。需要多个 Agent 协作时走团队编排。</p>`),
      section(3, "agent-tools", "工具池三层过滤", `
        <p>规划器看到的工具不是绑定关系的原样拷贝，而是按三层依次收窄的结果。</p>
        ${code(`Agent 绑定的工具 (load_bound_tools)
  ↓ 第一层：子 Run 全局禁止   SUBRUN_DISALLOWED_TOOLS = {ask_user}
  ↓ 第二层：运行沙箱         apply_sandbox → 风险上限 + 排除需审批工具
  ↓ 第三层：Agent 白名单     allowed_tools（为空表示不限制）
最终工具池 → 规划器`)}
        ${table(["层", "规则", "效果"], [
          ["全局禁止", "受限子 Run 看不到 <code>ask_user</code>", "子 Run 不会把父 Run 挂在等待用户回答上；澄清由父 Agent 发起"],
          ["运行沙箱", "风险上限默认 CRITICAL，受限子 Run 钳到 MEDIUM 并排除需审批工具", "委派不能把高风险动作洗成低风险子任务"],
          ["Agent 白名单", "<code>allowed_tools</code> 非空时取交集", "Agent 定义决定能力边界，策略只能再收紧"],
        ])}
        ${code(`policy = apply_sandbox(normalize_policy(...), profile)
bound_tools = filter_tools(
    load_bound_tools(db, tenant_id, agent_id),
    policy["allowed_tools"], policy["max_risk_level"],
    policy["exclude_approval_required"], policy.get("disallowed_tools"),
)`)}
        <p class="doc-meta">只读模式会在沙箱之后再把风险上限压到 LOW；沙箱在执行时重新施加，所以改库里的策略行也无法给子 Run 提权。</p>`),
      section(4, "agent-lineage", "父子运行与约束", `
        <ul>
          <li><code>agent_runs</code> 上的 <code>parent_run_id</code>、<code>delegation_depth</code>、<code>sandbox_profile</code> 三个字段定义血缘与边界。</li>
          <li>数据库约束允许深度 0–4；运行时上限由 <code>IPX_MAX_DELEGATION_DEPTH</code> 控制，默认只允许一跳（编排 Agent → 专家 Agent）。</li>
          <li>超过深度上限的委派在创建子 Run 之前就返回 422，不会留下半条链路。</li>
          <li>子 Run 超时或失败时：子 Run 标记为 failed，父 Run 同步失败，委派记录写入 <code>error</code> 与 <code>duration_ms</code>。</li>
          <li>每次委派都会写 <code>agent.delegate.start</code> 与 <code>agent.delegate</code> 两条审计。</li>
        </ul>`),
      section(5, "agent-context", "上下文与状态传递", `
        ${table(["资源", "子 Run 的行为"], [
          ["会话", "新建独立 <code>agent_conversations</code>，与父会话互不可见"],
          ["上下文", "由 <code>build_context()</code> 重新组装：租户规范、用户偏好与记忆、事实、技能、Web 指南"],
          ["消息历史", "不继承父 Run 的历史；父 Run 只接收最终 answer 与 citations"],
          ["取消", "执行器轮询 Run 状态，父 Run 取消后子 Run 不再继续执行"],
          ["审计", "父子两侧都能从 <code>agent_delegations</code> 追溯"],
        ])}
        <p class="doc-meta">这意味着子 Agent 的判断依据来自它自己的上下文，而不是父 Agent 的对话记忆；需要共享的信息必须写进委派问题里。</p>`),
      section(6, "agent-constants", "关键常量", `
        ${table(["常量", "值", "作用"], [
          ["<code>MAX_DELEGATION_DEPTH</code>", "4", "数据库允许的最大委派深度"],
          ["<code>IPX_MAX_DELEGATION_DEPTH</code>", "默认 1", "运行时实际生效的深度上限"],
          ["<code>IPX_DELEGATION_TIMEOUT_SECONDS</code>", "默认 120", "单次委派的超时秒数"],
          ["<code>SANDBOX_MAX_RISK</code>", "MEDIUM", "受限子 Run 的风险天花板"],
          ["<code>SUBRUN_DISALLOWED_TOOLS</code>", "ask_user", "子 Run 永远看不到的工具"],
          ["<code>agent_max_steps()</code>", "按 Agent 定义", "单次运行可规划的步数上限"],
        ])}`),
      section(7, "agent-gaps", "尚未实现的机制", `
        <p>以下能力在参考实现里存在，IPX 尚未提供，因此页面不做展示：</p>
        <ul>
          <li>Fork 子 Agent：与父会话共享字节一致前缀以命中提示词缓存。</li>
          <li>异步后台子 Agent：创建后立即返回、完成后回调通知。</li>
          <li>进程级队友与邮箱通信（tmux / iTerm2 / 文件收件箱）。</li>
          <li>子 Agent 专属的三级记忆目录。</li>
        </ul>`),
    ],
  });
}

export function renderMemoryInternals(): string {
  return docPage({
    title: "记忆系统实现原理",
    lead: "从规则提取到后台归纳，拆解长期记忆的写入、去重、检索、注入与过期。",
    actions: `<a class="btn" href="#/app/memory">上下文与记忆</a>`,
    index: [
      "整体架构",
      "数据模型与作用域",
      "写入路径",
      "检索与注入",
      "寿命、新鲜度与互斥",
      "关键常量",
      "尚未实现的机制",
    ],
    sections: [
      section(1, "mem-arch", "整体架构", `
        <p>记忆系统是数据库里的 owner-scoped 记录，没有索引文件，也不依赖向量库。</p>
        ${table(["模块", "源文件", "职责"], [
          ["存取与排序", "<code>services/agent_runtime/memory.py</code>", "<code>store_memory()</code> / <code>load_memories()</code> / <code>rank_memories()</code>"],
          ["写入提取", "同上", "规则提取 <code>remember_from_question()</code> 与 LLM 提取 <code>extract_run_memories()</code>"],
          ["上下文注入", "<code>services/context_engine/bundle.py</code> · <code>_memory_items()</code>", "把命中的记忆放进 <code>preferences</code> 段，受段预算约束"],
          ["HTTP 接口", "<code>services/api/routers/memory.py</code>", "<code>POST /api/memories</code>、<code>GET /api/memories/me</code>、管理员巡检、软删"],
          ["存储", "<code>agent_memories</code> 表", "V034 建表，V069 补齐 <code>user/feedback/project/reference</code> 分类"],
          ["桌面入口", "<code>#/app/memory</code>", "查看、手工新增、按类型过滤与忘记"],
        ])}`),
      section(2, "mem-model", "数据模型与作用域", `
        ${table(["字段", "含义"], [
          ["<code>tenant_id</code> / <code>user_id</code>", "隔离边界：跨租户、跨用户的记忆永不互相读取"],
          ["<code>agent_id</code>", "为空表示用户全局；非空表示只对那个 Agent 生效"],
          ["<code>kind</code>", "<code>user</code>、<code>feedback</code>、<code>project</code>、<code>reference</code>，兼容旧值 <code>preference/instruction/fact</code>"],
          ["<code>content</code> / <code>content_hash</code>", "正文与归一化哈希（小写、压缩空白后 sha256）"],
          ["<code>confidence</code>", "0–1，规则提取 0.6，LLM 提取要求 ≥0.78"],
          ["<code>source</code>", "<code>explicit</code>（手工）、<code>extracted</code>（规则或模型提取）、<code>imported</code>"],
          ["<code>status</code>", "<code>active</code> / <code>deleted</code>，删除是软删，保留审计痕迹"],
          ["<code>expires_at</code>", "过期时间；读取时在 SQL 层过滤"],
        ])}
        <p class="doc-meta">用户全局记忆对所有 Agent 可用；Agent 级记忆只在该 Agent 运行时加载。<code>GET /api/memories/me</code> 默认展示全部作用域，便于用户核对。</p>`),
      section(3, "mem-write", "写入路径", `
        ${table(["路径", "触发", "规则"], [
          ["规则提取", "每次运行开始时扫描用户问题", "四条中文模式：请记住、以后…、我的偏好是…、不要忘记；置信度 0.6，TTL 90 天"],
          ["LLM 提取", "运行完成后的后台线程", "读最近 16 条消息并脱敏，模型只输出 JSON；置信度 0.78–1，长度 8–500 字，单次最多 8 条"],
          ["手工写入", "<code>POST /api/memories</code>", "本人或管理员；可指定 <code>agent_id</code> 与过期时间；重复内容返回 409"],
        ])}
        <p>三类写入共用同一条去重与替代逻辑：</p>
        ${code(`归一化 → sha256
  同一 owner + 作用域 + kind 下命中相同哈希 → 视为重复，拒绝写入
  词元覆盖度 ≥ SUPERSEDE_OVERLAP 且同 kind → 旧记录软删，保留新表述
  source=extracted 的新记忆遇到 source=explicit 的旧记忆 → 只新增，不替代`)}
        <p class="doc-meta">替代用包含度而不是编辑距离：新表述把旧规则扩写得更完整时替换它，避免同一规范在提示词里出现两遍。</p>`),
      section(4, "mem-read", "检索与注入", `
        <p>检索是确定性的，不额外调用模型：</p>
        ${code(`候选 = 全局记忆 + 当前 Agent 记忆（active 且未过期）
打分 = 查询词元命中率
     + 0.12（user/feedback/preference/instruction 稳定类型）
     + 0.08 × confidence
     + 0.04 × 新鲜度
阈值 0.16，取前 6 条；稳定类型可在不足时补齐名额`)}
        <ul>
          <li>注入位置：上下文包的 <code>preferences</code> 段，与规范、事实、技能并列。</li>
          <li>段预算 1500 字符；超出部分被丢弃并计入 <code>dropped.preferences</code>，不会截断半句话。</li>
          <li>用户说「忽略记忆 / 不要使用记忆」时，本次运行不注入任何记忆。</li>
        </ul>`),
      section(5, "mem-age", "寿命、新鲜度与互斥", `
        ${table(["机制", "实现"], [
          ["过期", "<code>expires_at</code> 为空表示长期；读取条件带 <code>expires_at &gt; now()</code>"],
          ["TTL", "规则提取 90 天；LLM 提取按类型：user/feedback 365 天，project 90 天，reference 180 天"],
          ["新鲜度", "创建超过 30 天的记忆在注入时追加「较旧，引用前请复核」"],
          ["互斥", "本次运行已由规则写入记忆时，跳过该次 LLM 自动提取，避免同一事实写两遍"],
          ["失败隔离", "后台提取异常只记日志，不影响已经返回的答案"],
        ])}
        <p class="doc-meta">自动提取可用 <code>IPX_AGENT_MEMORY_AUTO_EXTRACT</code> 关闭；关闭后历史记忆仍会正常召回。</p>`),
      section(6, "mem-constants", "关键常量", `
        ${table(["常量", "值", "作用"], [
          ["<code>MAX_CONTEXT_MEMORIES</code>", "20", "单次加载的候选上限"],
          ["<code>MAX_RECALL_MEMORIES</code>", "6", "实际注入的记忆条数上限"],
          ["<code>MAX_CONTENT_CHARS</code>", "2000", "单条记忆正文上限"],
          ["<code>DEFAULT_TTL_DAYS</code>", "90", "规则提取与手工写入的默认 TTL"],
          ["<code>SUPERSEDE_OVERLAP</code>", "0.8", "判定近重复的覆盖度阈值"],
          ["<code>SUPERSEDE_MIN_CHARS</code>", "6", "低于该长度的文本不参与替代"],
        ])}`),
      section(7, "mem-gaps", "尚未实现的机制", `
        <ul>
          <li>团队共享记忆：当前记忆只属于单个用户，没有租户级记忆同步。</li>
          <li>索引文件（MEMORY.md 一类）与按行/字节截断：IPX 用数据库与段预算替代。</li>
          <li>用模型挑选相关记忆的选择器：当前是确定性打分。</li>
          <li>记忆使用次数与衰减回写：新鲜度只读 <code>created_at</code>。</li>
        </ul>`),
    ],
  });
}
