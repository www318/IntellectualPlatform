import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { api } from "../api";
import { shortId } from "../lib/format";
import type { AuditLog, Organization, WorkflowRun, WorkflowSummary } from "../types";
import { Icon } from "./Icon";
import type { Notify } from "./Toast";

const SAMPLE_WORKFLOW = {
  nodes: [
    { id: "crm", type: "DATA_SET", data: { value: 10 } },
    { id: "erp", type: "DATA_SET", data: { value: 7 } },
    { id: "sum", type: "DATA_SUM", depends_on: ["crm", "erp"] },
    {
      id: "approved",
      type: "DATA_SET",
      depends_on: ["sum"],
      condition: { source: "sum", operator: "equals", value: 17 },
      data: { value: "条件满足" },
    },
  ],
};

interface Props {
  notify: Notify;
}

export function AdminWorkspace({ notify }: Props) {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [audit, setAudit] = useState<AuditLog[]>([]);
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [definition, setDefinition] = useState(() => JSON.stringify(SAMPLE_WORKFLOW, null, 2));
  const [detail, setDetail] = useState<WorkflowRun | null>(null);
  const [follow, setFollow] = useState<{ workflowId: string; runId: string } | null>(null);
  const pollTimer = useRef<number | null>(null);

  const loadOrganizations = useCallback(async () => {
    setOrganizations(await api.organizations());
  }, []);

  const loadAudit = useCallback(async () => {
    setAudit(await api.auditLogs(30));
  }, []);

  const loadWorkflows = useCallback(async () => {
    setWorkflows(await api.workflows());
  }, []);

  const loadRun = useCallback(
    async (workflowId: string, runId: string) => {
      const run = await api.workflowRun(runId);
      setDetail(run);
      if (["QUEUED", "RUNNING"].includes(run.status)) setFollow({ workflowId, runId });
      else setFollow(null);
    },
    [],
  );

  useEffect(() => {
    void Promise.all([loadOrganizations(), loadAudit(), loadWorkflows()]).catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载失败"),
    );
  }, [loadAudit, loadOrganizations, loadWorkflows, notify]);

  useEffect(() => {
    if (!follow) return;
    pollTimer.current = window.setTimeout(() => {
      void loadRun(follow.workflowId, follow.runId).catch(() => setFollow(null));
    }, 1500);
    return () => {
      if (pollTimer.current) window.clearTimeout(pollTimer.current);
    };
  }, [follow, loadRun]);

  function readDefinition(): unknown {
    let parsed: unknown;
    try {
      parsed = JSON.parse(definition);
    } catch {
      throw new Error("定义不是合法 JSON");
    }
    const nodes = (parsed as { nodes?: unknown }).nodes;
    if (!Array.isArray(nodes) || nodes.length === 0) throw new Error("定义必须包含非空 nodes 数组");
    return parsed;
  }

  async function createOrganization(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = String(new FormData(form).get("name") ?? "").trim();
    try {
      await api.createOrganization(name);
      form.reset();
      await Promise.all([loadOrganizations(), loadAudit()]);
      notify("组织已添加");
    } catch (error) {
      notify(error instanceof Error ? error.message : "添加失败");
    }
  }

  async function createWorkflow(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      const parsed = readDefinition();
      const created = await api.createWorkflow({
        name: String(data.get("name") ?? "").trim(),
        description: String(data.get("description") ?? "").trim(),
        definition: parsed,
      });
      const published = await api.publishWorkflow(created.id, parsed);
      await loadWorkflows();
      notify(`工作流已发布为 v${published.version}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建工作流失败");
    }
  }

  async function runWorkflow(workflow: WorkflowSummary) {
    try {
      const started = await api.runWorkflow(workflow.id);
      notify("工作流已提交到 Temporal");
      await loadRun(workflow.id, started.run_id);
      await loadWorkflows();
    } catch (error) {
      notify(error instanceof Error ? error.message : "启动失败");
    }
  }

  async function history(workflow: WorkflowSummary) {
    try {
      const runs = await api.workflowRuns(workflow.id, 20);
      if (runs.length === 0) {
        setDetail(null);
        notify("暂无运行记录");
        return;
      }
      await loadRun(workflow.id, runs[0].id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询失败");
    }
  }

  return (
    <section id="admin-workspace">
      <div className="toolbar">
        <div className="section-title">
          <h2>企业管理</h2>
          <span className="count">管理员</span>
        </div>
      </div>

      <div className="detail-columns">
        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>组织</h3>
              <p>管理当前租户的组织单位</p>
            </div>
          </div>
          <form id="org-form" className="inline-form" onSubmit={createOrganization}>
            <input name="name" required minLength={2} maxLength={160} placeholder="组织名称" />
            <button className="button primary" type="submit">
              添加组织
            </button>
          </form>
          <div id="org-list" className="document-list">
            {organizations.length === 0 ? (
              <div className="doc-empty">还没有组织</div>
            ) : (
              organizations.map((organization) => (
                <div key={organization.id} className="doc-row">
                  <div className="kb-icon">⌂</div>
                  <div className="doc-info">
                    <strong>{organization.name}</strong>
                    <small>{organization.department_count} 个部门</small>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>

        <section className="panel">
          <div className="panel-head">
            <div>
              <h3>操作审计</h3>
              <p>最近的账户与内容操作</p>
            </div>
          </div>
          <div id="audit-list" className="document-list">
            {audit.length === 0 ? (
              <div className="doc-empty">暂无审计记录</div>
            ) : (
              audit.map((entry, index) => (
                <div key={`${entry.resource_id}-${index}`} className="doc-row">
                  <div className="file-icon">
                    <Icon name="clock" size={15} />
                  </div>
                  <div className="doc-info">
                    <strong title={entry.resource_id}>
                      {entry.action} · {entry.resource_type}
                    </strong>
                    <small>
                      {shortId(entry.resource_id)} · {entry.created_at}
                    </small>
                  </div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      <section className="panel workflow-panel">
        <div className="panel-head">
          <div>
            <h3>工作流 Studio</h3>
            <p>定义、发布并运行受支持的 DAG 节点；每个已发布版本不可变。</p>
          </div>
          <button className="button subtle" type="button" onClick={() => void loadWorkflows().catch((error: unknown) => notify(error instanceof Error ? error.message : "刷新失败"))}>
            刷新
          </button>
        </div>

        <div className="workflow-layout">
          <div>
            <form id="workflow-create-form" className="workflow-form" onSubmit={createWorkflow}>
              <label>
                工作流名称
                <input name="name" required minLength={2} maxLength={160} placeholder="例如：销售数据汇总" />
              </label>
              <label>
                描述
                <input name="description" maxLength={1000} placeholder="流程用途" />
              </label>
              <label>
                定义 JSON
                <textarea
                  id="workflow-definition"
                  rows={15}
                  spellCheck={false}
                  required
                  value={definition}
                  onChange={(event) => setDefinition(event.target.value)}
                />
              </label>
              <div className="workflow-actions">
                <button className="button primary" type="submit">
                  创建并发布版本
                </button>
                <button
                  className="button subtle"
                  type="button"
                  onClick={() => {
                    try {
                      readDefinition();
                      notify("JSON 格式有效；保存时服务器还会校验 DAG 依赖与节点配置");
                    } catch (error) {
                      notify(`定义无效：${error instanceof Error ? error.message : "未知错误"}`);
                    }
                  }}
                >
                  本地校验
                </button>
              </div>
            </form>
            <p className="workflow-hint">目前支持 DATA_SET、DATA_COPY、DATA_MERGE、DATA_SUM 节点，以及 depends_on、条件、重试和 mark_compensated 声明。</p>
          </div>

          <div>
            <h4>已发布工作流</h4>
            <div id="workflow-list" className="document-list">
              {workflows.length === 0 ? (
                <div className="doc-empty">尚无已创建的工作流</div>
              ) : (
                workflows.map((workflow) => (
                  <div key={workflow.id} className="workflow-row">
                    <div className="doc-info">
                      <strong>{workflow.name}</strong>
                      <small>
                        版本 {workflow.active_version} · {workflow.run_count} 次运行
                      </small>
                    </div>
                    <button
                      className="button primary"
                      type="button"
                      disabled={workflow.active_version < 1}
                      onClick={() => void runWorkflow(workflow)}
                    >
                      运行
                    </button>
                    <button className="button subtle" type="button" onClick={() => void history(workflow)}>
                      历史
                    </button>
                  </div>
                ))
              )}
            </div>

            <h4 className="runs-heading">运行详情</h4>
            <div id="workflow-run-detail" className="run-detail">
              {detail === null ? (
                "选择一个工作流以查看运行历史。"
              ) : (
                <>
                  <div className="run-summary">
                    <strong>{detail.status}</strong>
                    <small>{detail.id}</small>
                  </div>
                  {detail.error && <p className="run-error">{detail.error}</p>}
                  <div className="run-nodes">
                    {(detail.nodes ?? []).map((node) => (
                      <div key={node.node_id} className="run-node">
                        <span>{node.node_id}</span>
                        <span className={`run-status ${(node.status || "").toLowerCase()}`}>{node.status}</span>
                        <code>{JSON.stringify(node.output ?? node.error ?? "")}</code>
                      </div>
                    ))}
                    {(detail.nodes ?? []).length === 0 && <div className="doc-empty">节点尚未开始</div>}
                  </div>
                  <details>
                    <summary>输出 JSON</summary>
                    <pre>{JSON.stringify(detail.result, null, 2)}</pre>
                  </details>
                </>
              )}
            </div>
          </div>
        </div>
      </section>
    </section>
  );
}
