import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api";
import type { KnowledgeBase, WorkflowNodeRun, WorkflowRun, WorkflowSummary } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  PageHeader,
  PrimaryButton,
  StatePill,
  StepCard,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";
import { WorkflowCanvas } from "../WorkflowCanvas";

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

const NODE_STATUS: Record<string, { label: string; tone: Tone }> = {
  SUCCEEDED: { label: "已完成", tone: "ok" },
  COMPLETED: { label: "已完成", tone: "ok" },
  RUNNING: { label: "运行中", tone: "warn" },
  PENDING: { label: "待执行", tone: "warn" },
  QUEUED: { label: "排队中", tone: "warn" },
  FAILED: { label: "失败", tone: "bad" },
  SKIPPED: { label: "已跳过", tone: "neutral" },
};

function nodeMeta(status?: string | null): { label: string; tone: Tone } {
  return NODE_STATUS[status ?? ""] ?? { label: status || "待执行", tone: "neutral" };
}

export function WorkflowsPage({ notify }: { notify: Notify }) {
  const [workflows, setWorkflows] = useState<WorkflowSummary[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [definition, setDefinition] = useState(() => JSON.stringify(SAMPLE_WORKFLOW, null, 2));
  const [detail, setDetail] = useState<WorkflowRun | null>(null);
  const [selectedWorkflowId, setSelectedWorkflowId] = useState("");
  const [selectedNodeId, setSelectedNodeId] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [follow, setFollow] = useState<{ workflowId: string; runId: string } | null>(null);

  const loadWorkflows = useCallback(async () => {
    setWorkflows(await api.workflows());
  }, []);

  const loadRun = useCallback(async (workflowId: string, runId: string) => {
    const run = await api.workflowRun(runId);
    setDetail(run);
    setSelectedNodeId(run.nodes?.[0]?.node_id ?? "");
    if (["QUEUED", "RUNNING"].includes(run.status)) setFollow({ workflowId, runId });
    else setFollow(null);
  }, []);

  useEffect(() => {
    void Promise.all([loadWorkflows(), api.knowledgeBases().then(setKnowledgeBases)]).catch(
      (error: unknown) => notify(error instanceof Error ? error.message : "加载工作流失败"),
    );
  }, [loadWorkflows, notify]);

  useEffect(() => {
    if (!follow) return;
    const timer = window.setTimeout(() => {
      void loadRun(follow.workflowId, follow.runId).catch(() => setFollow(null));
    }, 1500);
    return () => window.clearTimeout(timer);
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
      setDialogOpen(false);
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
      setSelectedWorkflowId(workflow.id);
      await loadRun(workflow.id, started.run_id);
      await loadWorkflows();
    } catch (error) {
      notify(error instanceof Error ? error.message : "启动失败");
    }
  }

  async function history(workflow: WorkflowSummary) {
    try {
      const runs = await api.workflowRuns(workflow.id, 20);
      setSelectedWorkflowId(workflow.id);
      if (runs.length === 0) {
        setDetail(null);
        setSelectedNodeId("");
        notify("暂无运行记录");
        return;
      }
      await loadRun(workflow.id, runs[0].id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "查询失败");
    }
  }

  const selectedWorkflow = workflows.find((workflow) => workflow.id === selectedWorkflowId) ?? null;
  const nodes: WorkflowNodeRun[] = detail?.nodes ?? [];
  const selectedNode = nodes.find((node) => node.node_id === selectedNodeId) ?? nodes[0] ?? null;

  return (
    <section className="cx-admin">
      <PageHeader
        title="工作流"
        subtitle="定义、发布并监控有审批和工具节点的业务流程。"
        actions={
          <PrimaryButton onClick={() => setDialogOpen(true)}>
            <Icon name="plus" size={15} />
            创建工作流
          </PrimaryButton>
        }
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel title="工作流画布" detail="从 Agent、MCP 工具和人工审批节点构建可恢复的流程。">
            <ul className="cx-admin-list">
              {workflows.map((workflow) => (
                <li key={workflow.id} className={selectedWorkflowId === workflow.id ? "is-active" : undefined}>
                  <DataRow
                    name={workflow.name}
                    detail={`版本 ${workflow.active_version} · ${workflow.run_count} 次运行${workflow.description ? ` · ${workflow.description}` : ""}`}
                    action="运行"
                    onAction={() => void runWorkflow(workflow)}
                  >
                    <button className="cx-link" type="button" onClick={() => void history(workflow)}>
                      历史
                    </button>
                  </DataRow>
                </li>
              ))}
              {workflows.length === 0 ? <EmptyHint>尚无已创建的工作流。</EmptyHint> : null}
            </ul>
          </ContentPanel>

          <ContentPanel title="执行链路" detail="从触发到交付，每一步都可追溯。">
            <div className="cx-admin-current">
              <span>
                当前选择：<strong>{selectedWorkflow?.name ?? "未选择工作流"}</strong>
              </span>
              <span>{detail ? `运行 ${detail.status} · ${detail.id.slice(0, 8)}` : "运行或查看历史后展示节点"}</span>
            </div>
            {nodes.length === 0 ? (
              <EmptyHint>还没有运行记录。选择上方工作流点击「运行」或「历史」。</EmptyHint>
            ) : (
              <div className="cx-admin-pipeline">
                {nodes.map((node, index) => (
                  <StepCard
                    key={node.node_id}
                    index={String(index + 1).padStart(2, "0")}
                    title={node.node_id}
                    detail="已记录输入、输出与执行耗时"
                    state={nodeMeta(node.status).label}
                    tone={nodeMeta(node.status).tone}
                    selected={selectedNode?.node_id === node.node_id}
                    onClick={() => setSelectedNodeId(node.node_id)}
                  />
                ))}
              </div>
            )}
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="节点详情" detail="选中步骤后可查看参数、结果和失败原因。">
            {selectedNode === null ? (
              <EmptyHint>选择一次运行后查看节点。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "状态", value: <StatePill label={nodeMeta(selectedNode.status).label} tone={nodeMeta(selectedNode.status).tone} /> },
                    { label: "节点", value: selectedNode.node_id },
                    { label: "错误", value: selectedNode.error || "—" },
                  ]}
                />
                <div className="cx-admin-actions">
                  <button
                    className="cx-link"
                    type="button"
                    onClick={() => notify(selectedNode.output ? "节点输出已展开在下方。" : "该节点没有输出。")}
                  >
                    查看运行
                  </button>
                </div>
                <details>
                  <summary>输出 JSON</summary>
                  <pre className="approval-pre">{JSON.stringify(selectedNode.output ?? {}, null, 2)}</pre>
                </details>
                {detail?.error ? <p className="cx-admin-note">{detail.error}</p> : null}
                <details>
                  <summary>运行输出</summary>
                  <pre className="approval-pre">{JSON.stringify(detail?.result ?? {}, null, 2)}</pre>
                </details>
              </>
            )}
          </ContentPanel>
        </div>
      </div>

      {dialogOpen ? (
        <dialog className="cx-admin-dialog cx-admin-dialog-wide" open>
          <form onSubmit={createWorkflow}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">Studio</span>
                <h2>创建工作流</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setDialogOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              工作流名称
              <input name="name" required minLength={2} maxLength={160} placeholder="例如：销售数据汇总" />
            </label>
            <label>
              描述
              <input name="description" maxLength={1000} placeholder="流程用途" />
            </label>
            <label>
              流程画布
              <WorkflowCanvas value={definition} onChange={setDefinition} knowledgeBases={knowledgeBases} />
            </label>
            <details className="wf-json">
              <summary>查看当前定义 JSON</summary>
              <pre>{definition}</pre>
            </details>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setDialogOpen(false)}>取消</button>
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
              <button className="button primary" type="submit">创建并发布版本</button>
            </div>
            <p className="workflow-hint">支持设置值、传递输入、合并列表、求和、知识问答五类节点；知识问答沿用检索与 ACL 过滤。</p>
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
