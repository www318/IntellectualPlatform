import { navigate } from "../router";
import { Button, PageHead } from "../ui";

export function A2APage() {
  return (
    <section className="view active" data-panel="a2a">
      <PageHead
        title="A2A"
        description="Agent 之间的标准协议发现、委派与结果交换。"
        actions={<>
          <span className="chip">规划中</span>
        </>}
      />
      <div className="ep-note">
        <strong>当前不可用</strong>
        <p>该能力尚未提供后端路由与数据结构，本页只说明规划边界，不包含可提交或可执行的操作。</p>
      </div>
      <section className="panel ep-panel">
        <div className="panel-head"><h2>依赖条件</h2></div>
        <ul className="ep-bullets">
          <li>Agent Card 与能力发现的数据结构</li>
          <li>跨租户/跨组织的身份与信任模型</li>
          <li>任务委派、超时、重试与幂等语义</li>
          <li>A2A 端点、审计与配额</li>
        </ul>
      </section>
      <section className="panel ep-panel">
        <div className="panel-head"><h2>当前可用的替代能力</h2></div>
        <p className="ep-muted">当前多 Agent 协作通过「Agent 团队」与「协作运行」在租户内完成；跨组织 A2A 协议尚未接入。</p>
        <div className="ep-plan-actions"><Button variant="primary" onClick={() => navigate("teams")}>打开 Agent 团队</Button></div>
      </section>
    </section>
  );
}
