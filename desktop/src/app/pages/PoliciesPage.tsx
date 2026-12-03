import type { ViewName } from "../../router";
import { useNavigate } from "../router";
import { useAuth } from "../auth";

interface CapabilityRow {
  name: string;
  detail: string;
  entry: string;
  view: ViewName | null;
}

const ROWS: CapabilityRow[] = [
  {
    name: "租户隔离",
    detail: "所有资源查询与写入都附带 tenant_id 约束。",
    entry: "已实现",
    view: null,
  },
  {
    name: "角色权限（RBAC）",
    detail: "管理员与普通成员角色；管理分区对普通成员显示权限说明。",
    entry: "已实现",
    view: "settings",
  },
  {
    name: "文档 ACL",
    detail: "文档级 ACL 条目在知识库文档详情中维护。",
    entry: "知识库",
    view: "knowledge",
  },
  {
    name: "工具审批",
    detail: "高风险工具执行前创建审批；不同管理员批准/拒绝。",
    entry: "审批中心",
    view: "approvals",
  },
  {
    name: "运行权限模式",
    detail: "运行记录保留 permission_mode；等待审批的运行会暂停在事件流中。",
    entry: "运行记录",
    view: "tasks",
  },
  {
    name: "自动化限制",
    detail: "调度可限制允许工具与最高风险级别。",
    entry: "自动化",
    view: "automations",
  },
  {
    name: "审计记录",
    detail: "关键写操作写入 audit_logs；可按操作、资源与用户查看。",
    entry: "审计日志",
    view: "audit",
  },
];

export function PoliciesPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const navigate = useNavigate();

  if (!canManage) {
    return (
      <section className="view active" data-panel="policies">
        <div className="page-head">
          <div>
            <h1>策略与安全</h1>
            <p>Guard 能力分布在执行发生的地方：权限门、文档 ACL、工具审批、运行权限与审计。</p>
          </div>
        </div>
        <section className="panel">
          <div className="panel-body">
            <strong>仅管理员可访问</strong>
            <p className="ep-muted">
              当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。
            </p>
          </div>
        </section>
      </section>
    );
  }

  return (
    <section className="view active" data-panel="policies">
      <div className="page-head">
        <div>
          <h1>策略与安全</h1>
          <p>Guard 能力分布在执行发生的地方：权限门、文档 ACL、工具审批、运行权限与审计。</p>
        </div>
        <div className="actions">
          <span className="chip">只读盘点</span>
        </div>
      </div>

      <div className="ep-note">
        <strong>当前可用范围</strong>
        <p>本页只盘点现有 Guard 能力与入口，不提供策略编辑。策略编辑器、ABAC 条件、策略 Diff 与策略模拟尚未实现。</p>
      </div>

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>现有能力</h2>
        </div>
        <div className="ep-table-wrap">
          <table className="ep-table">
            <thead>
              <tr>
                <th>能力</th>
                <th>当前实现</th>
                <th>入口</th>
              </tr>
            </thead>
            <tbody>
              {ROWS.map((row) => (
                <tr key={row.name}>
                  <td><strong>{row.name}</strong></td>
                  <td>{row.detail}</td>
                  <td>
                    {row.view ? (
                      <button
                        className="ep-link"
                        type="button"
                        onClick={() => {
                          if (row.view) navigate(row.view);
                        }}
                      >
                        {row.entry}
                      </button>
                    ) : (
                      <span className="chip ok">{row.entry}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>尚未提供</h2>
        </div>
        <ul className="ep-bullets">
          <li>可视化策略编辑器与策略版本 Diff。</li>
          <li>ABAC 条件（部门、时间、数据分级）与策略模拟。</li>
          <li>跨租户/跨组织的信任与联邦策略。</li>
          <li>密钥与凭证保险库的统一治理界面。</li>
        </ul>
      </section>
    </section>
  );
}
