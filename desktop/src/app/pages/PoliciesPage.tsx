import type { ViewName } from "../../router";
import { useNavigate } from "../router";
import { useAuth } from "../auth";
import { AdminWorkspaceNav } from "../AdminWorkspaceNav";
import { DataTable, PageHead } from "../ui";

interface CapabilityRow {
  name: string;
  detail: string;
  entry: string;
  tone: "ok" | "warn" | "info";
  view: ViewName | null;
}

const ROWS: CapabilityRow[] = [
  {
    name: "租户隔离",
    detail: "所有资源查询与写入都附带 tenant_id 约束。",
    entry: "已实现",
    tone: "ok",
    view: null,
  },
  {
    name: "角色权限（RBAC）",
    detail: "roles / user_roles 与 require_admin 已存在；没有角色列表、分配或权限矩阵端点。",
    entry: "只读边界",
    tone: "warn",
    view: null,
  },
  {
    name: "文档 ACL",
    detail: "文档级 ACL 条目在知识库文档详情中维护。",
    entry: "知识库",
    tone: "ok",
    view: "knowledge",
  },
  {
    name: "工具审批",
    detail: "高风险工具执行前创建审批；不同管理员批准/拒绝。",
    entry: "审批中心",
    tone: "ok",
    view: "approvals",
  },
  {
    name: "运行权限模式",
    detail: "运行记录保留 permission_mode；等待审批的运行会暂停在事件流中。",
    entry: "运行记录",
    tone: "ok",
    view: "tasks",
  },
  {
    name: "自动化限制",
    detail: "调度可限制允许工具与最高风险级别。",
    entry: "自动化",
    tone: "ok",
    view: "automations",
  },
  {
    name: "审计记录",
    detail: "关键写操作写入 audit_logs；只读，最近最多 500 条，无导出与保留期。",
    entry: "审计日志",
    tone: "info",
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
        <PageHead
          title="策略与安全"
          description="Guard 能力分布在执行发生的地方：权限门、文档 ACL、工具审批、运行权限与审计。"
        />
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
      <PageHead
        title="策略与安全"
        description="Guard 能力分布在执行发生的地方：权限门、文档 ACL、工具审批、运行权限与审计。"
        actions={<>
          <span className="chip">只读盘点</span>
        </>}
      />

      <AdminWorkspaceNav active="governance" />

      <div className="ep-note">
        <strong>当前可用范围</strong>
        <p>本页只盘点现有 Guard 能力与入口，不提供策略编辑。策略编辑器、ABAC 条件、策略 Diff 与策略模拟尚未实现。</p>
      </div>

      <div className="ep-grid-2">
        <section className="panel ep-panel">
          <div className="panel-head"><h2>当前账号角色</h2></div>
          <div className="panel-body">
            {user?.roles?.length ? (
              <div className="aw-tag-row">
                {user.roles.map((role) => <span className="chip info" key={role}>{role}</span>)}
              </div>
            ) : (
              <p className="ep-muted">GET /auth/me 未返回角色。</p>
            )}
            <p className="aw-inline-note">
              当前角色来自 <code>/auth/me</code>；成员列表接口不返回角色，无法在本页展示其他人的角色。
            </p>
          </div>
        </section>

        <section className="panel ep-panel">
          <div className="panel-head"><h2>成员与角色边界</h2></div>
          <div className="panel-body">
            <ul className="ep-bullets">
              <li>邀请成员、停用/启用成员：没有端点。</li>
              <li>角色列表、角色分配、权限矩阵：schema 存在，API 未提供。</li>
              <li>部门层级与部门成员：身份服务端点未接入 edge。</li>
            </ul>
          </div>
        </section>
      </div>

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>现有能力</h2>
        </div>
        <DataTable<CapabilityRow>
          columns={[
            { key: "name", header: "能力", render: (row) => <strong>{row.name}</strong> },
            { key: "detail", header: "当前实现", render: (row) => row.detail },
            {
              key: "entry",
              header: "入口",
              render: (row) =>
                row.view ? (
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
                  <span className={`chip ${row.tone}`}>{row.entry}</span>
                ),
            },
          ]}
          rows={ROWS}
          rowKey={(row) => row.name}
        />
      </section>

      <section className="panel ep-panel">
        <div className="panel-head">
          <h2>尚未提供</h2>
        </div>
        <ul className="ep-bullets">
          <li>可视化策略编辑器、策略版本 Diff、ABAC 条件与策略模拟。</li>
          <li>成员邀请、停用/启用、角色分配与部门成员管理。</li>
          <li>租户资料与安全策略、SSO / SAML / OIDC、SCIM 与域名验证。</li>
          <li>审计导出、保留期与告警规则。</li>
          <li>跨租户/跨组织的信任与联邦策略。</li>
        </ul>
      </section>
    </section>
  );
}
