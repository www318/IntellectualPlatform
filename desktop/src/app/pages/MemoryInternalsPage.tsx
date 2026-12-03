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
  "整体架构",
  "数据模型与作用域",
  "写入路径",
  "检索与注入",
  "寿命、新鲜度与互斥",
  "关键常量",
  "尚未实现的机制",
];

export function MemoryInternalsPage() {
  return (
    <section className="view active" data-panel="memory-internals">
      <div className="page-head">
        <div>
          <h1>记忆系统实现原理</h1>
          <p>从规则提取到后台归纳，拆解长期记忆的写入、去重、检索、注入与过期。</p>
        </div>
        <div className="actions"><a className="btn" href="#/app/memory">上下文与记忆</a></div>
      </div>
      <div className="doc-layout">
        <nav className="doc-index" aria-label="章节">
          <span>章节</span>
          <ol>{CHAPTERS.map((item) => <li key={item}>{item}</li>)}</ol>
          <small>核对于 2026-12-01，对应仓库当前实现。</small>
        </nav>
        <article className="doc-body">
          <DocSection index={1} id="mem-arch" title="整体架构">
            <p>记忆系统是数据库里的 owner-scoped 记录，没有索引文件，也不依赖向量库。</p>
            <DocTable
              headers={["模块", "源文件", "职责"]}
              rows={[
                ["存取与排序", <><code>services/agent_runtime/memory.py</code></>, <><code>store_memory()</code> / <code>load_memories()</code> / <code>rank_memories()</code></>],
                ["写入提取", "同上", <>规则提取 <code>remember_from_question()</code> 与 LLM 提取 <code>extract_run_memories()</code></>],
                ["上下文注入", <><code>services/context_engine/bundle.py</code> · <code>_memory_items()</code></>, <>把命中的记忆放进 <code>preferences</code> 段，受段预算约束</>],
                ["HTTP 接口", <><code>services/api/routers/memory.py</code></>, <><code>POST /api/memories</code>、<code>GET /api/memories/me</code>、管理员巡检、软删</>],
                ["存储", <><code>agent_memories</code> 表</>, <>V034 建表，V069 补齐 <code>user/feedback/project/reference</code> 分类</>],
                ["桌面入口", <><code>#/app/memory</code></>, "查看、手工新增、按类型过滤与忘记"],
              ]}
            />
          </DocSection>

          <DocSection index={2} id="mem-model" title="数据模型与作用域">
            <DocTable
              headers={["字段", "含义"]}
              rows={[
                [<><code>tenant_id</code> / <code>user_id</code></>, "隔离边界：跨租户、跨用户的记忆永不互相读取"],
                [<code>agent_id</code>, "为空表示用户全局；非空表示只对那个 Agent 生效"],
                [<code>kind</code>, <><code>user</code>、<code>feedback</code>、<code>project</code>、<code>reference</code>，兼容旧值 <code>preference/instruction/fact</code></>],
                [<><code>content</code> / <code>content_hash</code></>, "正文与归一化哈希（小写、压缩空白后 sha256）"],
                [<code>confidence</code>, "0–1，规则提取 0.6，LLM 提取要求 ≥0.78"],
                [<code>source</code>, <><code>explicit</code>（手工）、<code>extracted</code>（规则或模型提取）、<code>imported</code></>],
                [<code>status</code>, <><code>active</code> / <code>deleted</code>，删除是软删，保留审计痕迹</>],
                [<code>expires_at</code>, "过期时间；读取时在 SQL 层过滤"],
              ]}
            />
            <p className="doc-meta">用户全局记忆对所有 Agent 可用；Agent 级记忆只在该 Agent 运行时加载。<code>GET /api/memories/me</code> 默认展示全部作用域，便于用户核对。</p>
          </DocSection>

          <DocSection index={3} id="mem-write" title="写入路径">
            <DocTable
              headers={["路径", "触发", "规则"]}
              rows={[
                ["规则提取", "每次运行开始时扫描用户问题", "四条中文模式：请记住、以后…、我的偏好是…、不要忘记；置信度 0.6，TTL 90 天"],
                ["LLM 提取", "运行完成后的后台线程", "读最近 16 条消息并脱敏，模型只输出 JSON；置信度 0.78–1，长度 8–500 字，单次最多 8 条"],
                ["手工写入", <><code>POST /api/memories</code></>, <>本人或管理员；可指定 <code>agent_id</code> 与过期时间；重复内容返回 409</>],
              ]}
            />
            <p>三类写入共用同一条去重与替代逻辑：</p>
            <pre className="doc-code">{`归一化 → sha256
  同一 owner + 作用域 + kind 下命中相同哈希 → 视为重复，拒绝写入
  词元覆盖度 ≥ SUPERSEDE_OVERLAP 且同 kind → 旧记录软删，保留新表述
  source=extracted 的新记忆遇到 source=explicit 的旧记忆 → 只新增，不替代`}</pre>
            <p className="doc-meta">替代用包含度而不是编辑距离：新表述把旧规则扩写得更完整时替换它，避免同一规范在提示词里出现两遍。</p>
          </DocSection>

          <DocSection index={4} id="mem-read" title="检索与注入">
            <p>检索是确定性的，不额外调用模型：</p>
            <pre className="doc-code">{`候选 = 全局记忆 + 当前 Agent 记忆（active 且未过期）
打分 = 查询词元命中率
     + 0.12（user/feedback/preference/instruction 稳定类型）
     + 0.08 × confidence
     + 0.04 × 新鲜度
阈值 0.16，取前 6 条；稳定类型可在不足时补齐名额`}</pre>
            <ul>
              <li>注入位置：上下文包的 <code>preferences</code> 段，与规范、事实、技能并列。</li>
              <li>段预算 1500 字符；超出部分被丢弃并计入 <code>dropped.preferences</code>，不会截断半句话。</li>
              <li>用户说「忽略记忆 / 不要使用记忆」时，本次运行不注入任何记忆。</li>
            </ul>
          </DocSection>

          <DocSection index={5} id="mem-age" title="寿命、新鲜度与互斥">
            <DocTable
              headers={["机制", "实现"]}
              rows={[
                ["过期", <><code>expires_at</code> 为空表示长期；读取条件带 <code>expires_at &gt; now()</code></>],
                ["TTL", "规则提取 90 天；LLM 提取按类型：user/feedback 365 天，project 90 天，reference 180 天"],
                ["新鲜度", "创建超过 30 天的记忆在注入时追加「较旧，引用前请复核」"],
                ["互斥", "本次运行已由规则写入记忆时，跳过该次 LLM 自动提取，避免同一事实写两遍"],
                ["失败隔离", "后台提取异常只记日志，不影响已经返回的答案"],
              ]}
            />
            <p className="doc-meta">自动提取可用 <code>IPX_AGENT_MEMORY_AUTO_EXTRACT</code> 关闭；关闭后历史记忆仍会正常召回。</p>
          </DocSection>

          <DocSection index={6} id="mem-constants" title="关键常量">
            <DocTable
              headers={["常量", "值", "作用"]}
              rows={[
                [<code>MAX_CONTEXT_MEMORIES</code>, "20", "单次加载的候选上限"],
                [<code>MAX_RECALL_MEMORIES</code>, "6", "实际注入的记忆条数上限"],
                [<code>MAX_CONTENT_CHARS</code>, "2000", "单条记忆正文上限"],
                [<code>DEFAULT_TTL_DAYS</code>, "90", "规则提取与手工写入的默认 TTL"],
                [<code>SUPERSEDE_OVERLAP</code>, "0.8", "判定近重复的覆盖度阈值"],
                [<code>SUPERSEDE_MIN_CHARS</code>, "6", "低于该长度的文本不参与替代"],
              ]}
            />
          </DocSection>

          <DocSection index={7} id="mem-gaps" title="尚未实现的机制">
            <ul>
              <li>团队共享记忆：当前记忆只属于单个用户，没有租户级记忆同步。</li>
              <li>索引文件（MEMORY.md 一类）与按行/字节截断：IPX 用数据库与段预算替代。</li>
              <li>用模型挑选相关记忆的选择器：当前是确定性打分。</li>
              <li>记忆使用次数与衰减回写：新鲜度只读 <code>created_at</code>。</li>
            </ul>
          </DocSection>
        </article>
      </div>
    </section>
  );
}
