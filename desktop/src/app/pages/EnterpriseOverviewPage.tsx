import { useCallback, useEffect, useState, type ReactNode } from "react";

import type {
  AuditLog,
  Budget,
  CostIntegrity,
  CostSummary,
  Department,
  Organization,
  User,
} from "../../types";
import { fmtTime } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { AdminWorkspaceNav } from "../AdminWorkspaceNav";
import { navigate } from "../router";
import { Button, EmptyState, ErrorState, LoadingState, PageHead, Panel } from "../ui";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function money(value: number): string {
  return `$${Number(value || 0).toFixed(2)}`;
}

interface Loaded {
  organizations: Organization[];
  departments: Department[];
  users: User[];
  budgets: Budget[];
  summary: CostSummary[];
  integrity: CostIntegrity | null;
  audit: AuditLog[];
}

const EMPTY: Loaded = {
  organizations: [],
  departments: [],
  users: [],
  budgets: [],
  summary: [],
  integrity: null,
  audit: [],
};

type SectionKey = keyof Loaded;

const SECTION_LABELS: Record<SectionKey, string> = {
  organizations: "组织",
  departments: "部门",
  users: "成员",
  budgets: "预算",
  summary: "成本汇总",
  integrity: "账本完整性",
  audit: "审计",
};

/**
 * 企业管理总览（UX-29）。
 *
 * 只聚合已有端点；任一分区失败只标记该分区，不用空数组掩盖故障。
 */
export function EnterpriseOverviewPage() {
  const { user } = useAuth();
  const canManage = (user?.roles ?? []).includes("admin");
  const [data, setData] = useState<Loaded>(EMPTY);
  const [errors, setErrors] = useState<Partial<Record<SectionKey, string>>>({});
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    const results = await Promise.allSettled([
      client.request<Organization[]>("/organizations"),
      client.request<Department[]>("/departments"),
      client.request<User[]>("/users"),
      client.request<Budget[]>("/budgets"),
      client.request<CostSummary[]>("/costs/summary?group_by=model"),
      client.request<CostIntegrity>("/costs/integrity?days=7"),
      client.request<AuditLog[]>("/audit-logs?limit=10"),
    ]);
    if (!alive()) return;
    const [orgResult, deptResult, userResult, budgetResult, summaryResult, integrityResult, auditResult] = results;
    const next: Loaded = {
      organizations: orgResult.status === "fulfilled" ? orgResult.value : [],
      departments: deptResult.status === "fulfilled" ? deptResult.value : [],
      users: userResult.status === "fulfilled" ? userResult.value : [],
      budgets: budgetResult.status === "fulfilled" ? budgetResult.value : [],
      summary: summaryResult.status === "fulfilled" ? summaryResult.value : [],
      integrity: integrityResult.status === "fulfilled" ? integrityResult.value : null,
      audit: auditResult.status === "fulfilled" ? auditResult.value : [],
    };
    const failed: Partial<Record<SectionKey, string>> = {};
    if (orgResult.status === "rejected") failed.organizations = messageOf(orgResult.reason);
    if (deptResult.status === "rejected") failed.departments = messageOf(deptResult.reason);
    if (userResult.status === "rejected") failed.users = messageOf(userResult.reason);
    if (budgetResult.status === "rejected") failed.budgets = messageOf(budgetResult.reason);
    if (summaryResult.status === "rejected") failed.summary = messageOf(summaryResult.reason);
    if (integrityResult.status === "rejected") failed.integrity = messageOf(integrityResult.reason);
    if (auditResult.status === "rejected") failed.audit = messageOf(auditResult.reason);
    setData(next);
    setErrors(failed);
    setLoading(false);
  }, []);

  useEffect(() => {
    if (!canManage) return;
    let alive = true;
    void load(() => alive);
    return () => { alive = false; };
  }, [canManage, load]);

  if (!canManage) {
    return (
      <section className="view active" data-panel="enterprise-overview">
        <PageHead title="企业总览" description="组织、成员、预算与审计的统一入口。" />
        <section className="panel"><div className="panel-body">
          <strong>仅管理员可访问</strong>
          <p className="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
        </div></section>
      </section>
    );
  }

  const exceeded = data.budgets.filter((budget) => budget.state === "exceeded");
  const totalCost = data.summary.reduce((sum, item) => sum + Number(item.amount || 0), 0);
  const partial = Object.keys(errors).length > 0;

  function warnIf(key: SectionKey): ReactNode {
    const error = errors[key];
    return error ? <p className="aw-inline-warn">该分区不可用：{error}</p> : null;
  }

  function capabilityRow(
    title: string,
    detail: string,
    state: string,
    tone: string,
    view: Parameters<typeof navigate>[0],
  ) {
    return (
      <div className="aw-cap-row" key={title}>
        <div>
          <strong>{title}</strong>
          <div className="aw-cap-detail">{detail}</div>
        </div>
        <span className={`chip${tone ? ` ${tone}` : ""}`}>{state}</span>
        <Button size="sm" onClick={() => navigate(view)}>打开</Button>
      </div>
    );
  }

  return (
    <section className="view active" data-panel="enterprise-overview">
      <PageHead
        title="企业总览"
        description="组织、成员、预算、审计与能力边界在同一入口呈现。"
        actions={<Button onClick={() => void load()}>刷新</Button>}
      />

      <AdminWorkspaceNav active="overview" />

      {partial ? (
        <div className="aw-note warn" role="status">
          <strong>部分数据不可用</strong>
          <span>失败的只有 {Object.keys(errors).map((key) => SECTION_LABELS[key as SectionKey]).join(" / ")}；其余分区仍展示真实返回值。</span>
        </div>
      ) : null}

      {loading ? (
        <section className="panel"><div className="panel-body"><LoadingState rows={3} label="正在加载企业总览" /></div></section>
      ) : (
        <>
          <div className="ep-kpi-grid">
            <div className="ep-kpi">
              <span>组织</span>
              <strong>{data.organizations.length}</strong>
              <small>{data.departments.length} 个可读部门</small>
            </div>
            <div className="ep-kpi">
              <span>成员</span>
              <strong>{data.users.length}</strong>
              <small>仅活跃账号</small>
            </div>
            <div className="ep-kpi">
              <span>预算</span>
              <strong>{data.budgets.length}</strong>
              <small>{exceeded.length > 0 ? `${exceeded.length} 个已超额` : "暂无超额"}</small>
            </div>
            <div className="ep-kpi">
              <span>近 7 天成本</span>
              <strong>{money(totalCost)}</strong>
              <small>{data.integrity ? `${data.integrity.usage_calls} 次调用` : "账本未返回"}</small>
            </div>
          </div>

          <div className="aw-grid-2">
            <Panel title="管理范围">
              <div className="panel-body aw-cap-list">
                {capabilityRow("组织与成员", "GET /organizations · /departments · /users", "只读 + 建组织", "info", "settings")}
                {capabilityRow("成本与预算", "GET /budgets · /model-prices · /costs；可改超额策略", "可操作", "ok", "costs")}
                {capabilityRow("审计日志", "GET /audit-logs?limit=500；导出与保留期未提供", "只读", "info", "audit")}
                {capabilityRow("身份与连接", "OAuth、飞书群绑定与身份映射", "可操作", "ok", "integrations")}
                {capabilityRow("权限与策略", "能力地图与只读边界，不含策略编辑器", "只读", "info", "policies")}
                {warnIf("organizations")}
                {warnIf("users")}
                {warnIf("budgets")}
              </div>
            </Panel>

            <Panel title="预算状态">
              {errors.budgets ? (
                <div className="panel-body"><ErrorState title="预算加载失败" message={errors.budgets} retry={() => void load()} /></div>
              ) : data.budgets.length === 0 ? (
                <div className="panel-body"><EmptyState title="暂无预算" description="创建租户或项目预算后，这里会显示限额与超额状态。" /></div>
              ) : (
                <div className="panel-body aw-cap-list">
                  {data.budgets.slice(0, 5).map((budget) => (
                    <button
                      key={budget.id}
                      type="button"
                      className="aw-link-row"
                      onClick={() => navigate("costs")}
                    >
                      <span>
                        <strong>{budget.project_id ? "项目预算" : "租户预算"}</strong>
                        <small>{Math.round(Number(budget.ratio) * 100)}% · {budget.period} · {budget.policy}</small>
                      </span>
                      <span className={`chip${budget.state === "exceeded" ? " bad" : budget.state === "warning" ? " warn" : budget.state === "inactive" ? " na" : " ok"}`}>
                        {budget.state === "exceeded" ? "超额" : budget.state === "warning" ? "接近上限" : budget.state === "inactive" ? "未启用" : "正常"}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </Panel>
          </div>

          <div className="aw-grid-2">
            <Panel title="最近审计" actions={<span className="ep-muted">最近 {data.audit.length} 条</span>}>
              {errors.audit ? (
                <div className="panel-body"><ErrorState title="审计加载失败" message={errors.audit} retry={() => void load()} /></div>
              ) : data.audit.length === 0 ? (
                <div className="panel-body"><EmptyState title="暂无审计记录" description="关键写操作发生后会出现在这里。" /></div>
              ) : (
                <div className="panel-body aw-cap-list">
                  {data.audit.slice(0, 5).map((log, index) => (
                    <button
                      key={log.id ?? `${log.resource_type}-${log.resource_id}-${index}`}
                      type="button"
                      className="aw-link-row"
                      onClick={() => navigate("audit")}
                    >
                      <span>
                        <strong>{log.action}</strong>
                        <small>{log.resource_type} / {log.resource_id} · {fmtTime(log.created_at)}</small>
                      </span>
                      <span className="chip info">审计</span>
                    </button>
                  ))}
                </div>
              )}
            </Panel>

            <Panel title="账本与能力边界">
              <div className="panel-body aw-cap-list">
                {data.integrity ? (
                  <div className="aw-cap-row">
                    <div>
                      <strong>近 {data.integrity.days} 天账本</strong>
                      <div className="aw-cap-detail">
                        调用 {data.integrity.usage_calls} 次，已定价 {data.integrity.usage_priced} 次，
                        未定价 {data.integrity.usage_unpriced} 次，计价失败 {data.integrity.pricing_errors} 次。
                      </div>
                    </div>
                    <span className={`chip${data.integrity.complete ? " ok" : " warn"}`}>
                      {data.integrity.complete ? "完整" : "部分"}
                    </span>
                    <Button size="sm" onClick={() => navigate("costs")}>查看</Button>
                  </div>
                ) : (
                  <p className="aw-inline-warn">{errors.integrity ?? "账本完整性未返回"}</p>
                )}
                <div className="aw-cap-row">
                  <div>
                    <strong>成员角色与状态</strong>
                    <div className="aw-cap-detail">GET /users 只返回 id / email / display_name；没有角色、状态或部门字段。</div>
                  </div>
                  <span className="chip na">接口未返回</span>
                  <span className="aw-cap-detail">不补默认值</span>
                </div>
                <div className="aw-cap-row">
                  <div>
                    <strong>邀请 / 停用 / 角色分配</strong>
                    <div className="aw-cap-detail">users.status 与 user_roles 存在，但没有写入端点。</div>
                  </div>
                  <span className="chip bad">未提供</span>
                  <span className="aw-cap-detail">无动作</span>
                </div>
                <div className="aw-cap-row">
                  <div>
                    <strong>部门层级与成员</strong>
                    <div className="aw-cap-detail">identity-java 有部门树端点，但 edge 未代理 /api/v1/organizations。</div>
                  </div>
                  <span className="chip warn">不可达</span>
                  <span className="aw-cap-detail">不伪造层级</span>
                </div>
              </div>
            </Panel>
          </div>
        </>
      )}
    </section>
  );
}
