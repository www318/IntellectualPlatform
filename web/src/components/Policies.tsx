import { BoundaryNote, CapabilityBadge, PageHeader, Section, StatusChip } from "./ui";

export function Policies({ onNavigate }: { onNavigate: (view: string) => void }) {
  return (
    <>
      <PageHeader
        title="策略与安全"
        subtitle="Guard 能力分布在执行发生的地方：权限门、文档 ACL、工具审批、运行权限与审计。"
        badge={<CapabilityBadge state="partial" detail="只读盘点；策略编辑器未提供" />}
      />

      <BoundaryNote title="当前可用范围">
        本页只盘点现有 Guard 能力与入口，不提供策略编辑。策略编辑器、ABAC 条件、策略 Diff 与策略模拟尚未实现；不要在这里寻找可提交的表单。
      </BoundaryNote>

      <Section title="现有能力">
        <table className="ipx-table">
          <thead>
            <tr><th>能力</th><th>当前实现</th><th>入口</th></tr>
          </thead>
          <tbody>
            <tr>
              <td>租户隔离</td>
              <td>所有资源查询与写入都附带 tenant_id 约束。</td>
              <td><StatusChip tone="ok">已实现</StatusChip></td>
            </tr>
            <tr>
              <td>角色权限（RBAC）</td>
              <td>管理员与普通成员角色；管理分区对普通成员显示权限说明。</td>
              <td><button className="ipx-text-button" type="button" onClick={() => onNavigate("settings")}>系统设置</button></td>
            </tr>
            <tr>
              <td>文档 ACL</td>
              <td>文档级 ACL 条目在知识库文档详情中维护。</td>
              <td><button className="ipx-text-button" type="button" onClick={() => onNavigate("workspace")}>知识库</button></td>
            </tr>
            <tr>
              <td>工具审批</td>
              <td>高风险工具执行前创建审批；不同管理员批准/拒绝。</td>
              <td><button className="ipx-text-button" type="button" onClick={() => onNavigate("approvals")}>审批中心</button></td>
            </tr>
            <tr>
              <td>运行权限模式</td>
              <td>运行记录保留 permission_mode；等待审批的运行会暂停在事件流中。</td>
              <td><button className="ipx-text-button" type="button" onClick={() => onNavigate("runs")}>运行与 Trace</button></td>
            </tr>
            <tr>
              <td>自动化限制</td>
              <td>调度可限制允许工具与最高风险级别。</td>
              <td><button className="ipx-text-button" type="button" onClick={() => onNavigate("automations")}>自动化</button></td>
            </tr>
            <tr>
              <td>审计记录</td>
              <td>关键写操作写入 audit_logs；可按操作、资源与用户查看。</td>
              <td><button className="ipx-text-button" type="button" onClick={() => onNavigate("audit")}>审计日志</button></td>
            </tr>
          </tbody>
        </table>
      </Section>

      <Section title="尚未提供">
        <ul className="ipx-list">
          <li>可视化策略编辑器与策略版本 Diff。</li>
          <li>ABAC 条件（部门、时间、数据分级）与策略模拟。</li>
          <li>跨租户/跨组织的信任与联邦策略。</li>
          <li>密钥与凭证保险库的统一治理界面。</li>
        </ul>
      </Section>
    </>
  );
}
