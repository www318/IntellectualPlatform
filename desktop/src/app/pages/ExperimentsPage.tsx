import { useNavigate } from "../router";
import { Button, PageHead } from "../ui";

export function ExperimentsPage() {
  const navigate = useNavigate();
  return (
    <section className="view active" data-panel="experiments">
      <PageHead
        title="实验"
        description="评估集、基线、实验对比与回放。"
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
          <li>评估结果的持久化模型（样本、指标、阈值版本）</li>
          <li>评估集与基线管理界面</li>
          <li>实验对比与回放的数据契约</li>
          <li>与 CI / 发布门禁的关联</li>
        </ul>
      </section>
      <section className="panel ep-panel">
        <div className="panel-head"><h2>当前可用的替代能力</h2></div>
        <p className="ep-muted">「评估」页可以执行一次无状态评估并查看指标与阈值失败原因，但结果不会保存，也无法创建实验或对比历史基线。</p>
        <div className="ep-plan-actions">
          <Button variant="primary" onClick={() => navigate("evaluations")}>打开评估</Button>
        </div>
      </section>
    </section>
  );
}
