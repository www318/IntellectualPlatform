export function GraphPage() {
  return (
    <section className="view active" data-panel="graph">
      <div className="page-head">
        <div><h1>知识图谱</h1><p>企业级实体、关系与血缘的查询和治理。</p></div>
        <div className="actions"><span className="chip">规划中</span></div>
      </div>
      <div className="ep-note">
        <strong>当前不可用</strong>
        <p>该能力尚未提供后端路由与数据结构，本页只说明规划边界，不包含可提交或可执行的操作。</p>
      </div>
      <section className="panel ep-panel">
        <div className="panel-head"><h2>依赖条件</h2></div>
        <ul className="ep-bullets">
          <li>统一的实体与关系数据契约（跨文档、数据源与上下文）</li>
          <li>实体消歧、别名与合并的治理规则</li>
          <li>图谱查询 API 与增量构建任务</li>
          <li>节点/边权限继承与审计</li>
        </ul>
      </section>
      <section className="panel ep-panel">
        <div className="panel-head"><h2>当前可用的替代能力</h2></div>
        <p className="ep-muted">文档级关系图已在「知识库」的文档详情中提供；实体与事实可以在「上下文与记忆」中查询和维护。企业级图谱查询与可视化尚未提供。</p>
        <div className="ep-plan-actions"><a className="btn primary" href="#/app/knowledge">打开知识库</a></div>
      </section>
    </section>
  );
}
