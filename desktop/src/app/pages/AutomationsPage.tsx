import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type { AgentSchedule, AgentSummary, KnowledgeBase } from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";
import { DataTable, EmptyState } from "../ui";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="panel ep-panel">
      <div className="panel-head"><h2>{title}</h2></div>
      {children}
    </section>
  );
}

function intervalLabel(seconds: number): string {
  if (seconds % 86400 === 0) return `${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`;
  if (seconds % 60 === 0) return `${seconds / 60} 分钟`;
  return `${seconds} 秒`;
}

export function AutomationsPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");
  const [list, setList] = useState<AgentSchedule[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [kbs, setKbs] = useState<KnowledgeBase[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const loadRequestId = useRef(0);

  const load = useCallback(async () => {
    const request = ++loadRequestId.current;
    setLoading(true);
    setError(null);
    try {
      const [schedules, agentList, kbList] = await Promise.all([
        client.request<AgentSchedule[]>("/autonomy/schedules"),
        client.request<AgentSummary[]>("/agents"),
        client.request<KnowledgeBase[]>("/knowledge-bases"),
      ]);
      if (request !== loadRequestId.current) return;
      setList(schedules);
      setAgents(agentList);
      setKbs(kbList);
    } catch (cause) {
      if (request === loadRequestId.current) setError(messageOf(cause));
    } finally {
      if (request === loadRequestId.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!canManage) return;
    void load();
    return () => {
      loadRequestId.current += 1;
    };
  }, [canManage, load]);

  function toggleForm() {
    if (formOpen) {
      setFormOpen(false);
      setEditingId(null);
      return;
    }
    setEditingId(null);
    setFormOpen(true);
  }

  function editSchedule(id: string) {
    setEditingId(id);
    setFormOpen(true);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const text = (key: string) => String(form.get(key) ?? "").trim();
    const id = text("id");
    const name = text("name");
    const agentId = text("agent_id");
    const knowledgeBaseId = text("knowledge_base_id");
    const question = text("question");
    if (!name || !agentId || !knowledgeBaseId || !question) {
      toast("请填写名称、Agent、知识库与问题", "error");
      return;
    }
    const interval = Number(text("interval_seconds") || 3600);
    if (!Number.isFinite(interval) || interval < 60) {
      toast("间隔至少 60 秒", "error");
      return;
    }
    const payload = {
      name,
      agent_id: agentId,
      knowledge_base_id: knowledgeBaseId,
      question,
      interval_seconds: interval,
      allowed_tools: text("allowed_tools").split(",").map((item) => item.trim()).filter(Boolean),
      max_risk_level: (text("max_risk_level") || "MEDIUM") as AgentSchedule["max_risk_level"],
    };
    const label = id ? "更新自动化" : "创建自动化";
    setBusy(label);
    setError(null);
    try {
      if (id) {
        await client.request<AgentSchedule>(`/autonomy/schedules/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: payload,
        });
      } else {
        await client.request<AgentSchedule>("/autonomy/schedules", { method: "POST", body: payload });
      }
      setFormOpen(false);
      setEditingId(null);
      await load();
      toast("自动化已保存", "ok");
    } catch (cause) {
      const text2 = `${label}：${messageOf(cause)}`;
      setError(text2);
      toast(text2, "error");
    } finally {
      setBusy(null);
    }
  }

  async function runSchedule(id: string) {
    if (busy) return;
    const label = "立即运行";
    setBusy(label);
    setError(null);
    try {
      await client.request<{ run_id?: string; status?: string }>(
        `/autonomy/schedules/${encodeURIComponent(id)}/run`,
        { method: "POST" },
      );
      toast("已触发运行", "ok");
    } catch (cause) {
      const text = `${label}：${messageOf(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function toggleSchedule(schedule: AgentSchedule) {
    if (busy) return;
    const enabled = !schedule.enabled;
    const label = enabled ? "启用调度" : "停用调度";
    setBusy(label);
    setError(null);
    try {
      await client.request<AgentSchedule>(`/autonomy/schedules/${encodeURIComponent(schedule.id)}`, {
        method: "PATCH",
        body: { enabled },
      });
      await load();
      toast(enabled ? "调度已启用" : "调度已停用", "ok");
    } catch (cause) {
      const text = `${label}：${messageOf(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function deleteSchedule(schedule: AgentSchedule) {
    if (busy) return;
    const ok = await confirm({
      title: "删除自动化调度？",
      body: `将删除调度「${schedule.name}」。此操作无法撤销。`,
      confirmLabel: "删除调度",
      tone: "danger",
    });
    if (!ok) return;
    const id = schedule.id;
    const label = "删除调度";
    setBusy(label);
    setError(null);
    try {
      await client.request<null>(`/autonomy/schedules/${encodeURIComponent(id)}`, { method: "DELETE" });
      await load();
      toast("调度已删除", "ok");
    } catch (cause) {
      const text = `${label}：${messageOf(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="automations">
        <header className="page-head">
          <div>
            <h1>自动化</h1>
            <p>按固定间隔向 Agent 提问；允许工具与最高风险在调度层提前限制。</p>
          </div>
        </header>
        <section className="panel">
          <div className="panel-body">
            <strong>仅管理员可访问</strong>
            <p className="ep-muted">当前账户没有管理员角色。该页面包含租户级配置或全租户数据，请让管理员在 Web 或桌面端操作。</p>
          </div>
        </section>
      </section>
    );
  }

  const editing = list.find((item) => item.id === editingId) ?? null;

  return (
    <section className="view active" data-panel="automations">
      <header className="page-head">
        <div>
          <h1>自动化</h1>
          <p>按固定间隔向 Agent 提问；允许工具与最高风险在调度层提前限制。</p>
        </div>
        <div className="actions">
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
          <button className="btn primary" type="button" onClick={toggleForm}>
            {formOpen ? "取消" : "＋ 新建自动化"}
          </button>
        </div>
      </header>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {formOpen && (
        <form className="ep-form" key={editingId ?? "new"} onSubmit={(event) => void save(event)}>
          <input type="hidden" name="id" defaultValue={editing?.id ?? ""} />
          <label className="ep-field">
            <span>名称</span>
            <input name="name" required defaultValue={editing?.name ?? ""} />
          </label>
          <label className="ep-field">
            <span>Agent</span>
            <select name="agent_id" defaultValue={editing?.agent_id ?? agents[0]?.id ?? ""}>
              {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
            </select>
          </label>
          <label className="ep-field">
            <span>知识库</span>
            <select name="knowledge_base_id" defaultValue={editing?.knowledge_base_id ?? kbs[0]?.id ?? ""}>
              {kbs.map((kb) => <option key={kb.id} value={kb.id}>{kb.name}</option>)}
            </select>
          </label>
          <label className="ep-field">
            <span>问题</span>
            <input name="question" required defaultValue={editing?.question ?? ""} placeholder="定时向 Agent 提出的问题" />
          </label>
          <label className="ep-field">
            <span>间隔（秒）</span>
            <input name="interval_seconds" type="number" min={60} defaultValue={editing?.interval_seconds ?? 3600} />
          </label>
          <label className="ep-field">
            <span>允许工具</span>
            <input name="allowed_tools" defaultValue={(editing?.allowed_tools ?? []).join(", ")} placeholder="逗号分隔，留空表示不限制" />
          </label>
          <label className="ep-field">
            <span>最高风险</span>
            <select name="max_risk_level" defaultValue={editing?.max_risk_level ?? "MEDIUM"}>
              {["LOW", "MEDIUM", "HIGH", "CRITICAL"].map((level) => (
                <option key={level} value={level}>{level}</option>
              ))}
            </select>
          </label>
          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>保存自动化</button>
          </div>
        </form>
      )}

      {loading && list.length === 0 ? (
        <section className="panel"><div className="panel-body ep-loading">加载中…</div></section>
      ) : (
        <Panel title="调度">
          {list.length ? (
                        <DataTable<AgentSchedule>
              columns={[
                {
                  key: "name",
                  header: "名称",
                  render: (schedule) => (
                    <>
                      <strong>{schedule.name}</strong>
                      <div className="ep-muted">{schedule.question}</div>
                    </>
                  ),
                },
                {
                  key: "agent",
                  header: "Agent",
                  render: (schedule) => schedule.agent_name || schedule.agent_id,
                },
                {
                  key: "knowledge_base",
                  header: "知识库",
                  render: (schedule) => schedule.knowledge_base_name || schedule.knowledge_base_id,
                },
                {
                  key: "interval",
                  header: "间隔",
                  render: (schedule) => intervalLabel(schedule.interval_seconds),
                },
                {
                  key: "enabled",
                  header: "状态",
                  render: (schedule) =>
                    schedule.enabled ? <span className="chip ok">启用</span> : <span className="chip">停用</span>,
                },
                { key: "next_run", header: "下次", render: (schedule) => fmtTime(schedule.next_run_at) },
                { key: "last_run", header: "上次", render: (schedule) => fmtTime(schedule.last_run_at) },
                {
                  key: "last_error",
                  header: "错误",
                  render: (schedule) =>
                    schedule.last_error ? (
                      <span className="chip danger">{schedule.last_error.slice(0, 30)}</span>
                    ) : (
                      "—"
                    ),
                },
                {
                  key: "actions",
                  header: "操作",
                  cellClassName: "ep-actions-cell",
                  render: (schedule) => (
                    <>
                      <button
                        className="btn small"
                        type="button"
                        disabled={Boolean(busy)}
                        onClick={() => void runSchedule(schedule.id)}
                      >
                        运行
                      </button>
                      <button
                        className="btn small"
                        type="button"
                        disabled={Boolean(busy)}
                        onClick={() => void toggleSchedule(schedule)}
                      >
                        {schedule.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        className="btn small"
                        type="button"
                        disabled={Boolean(busy)}
                        onClick={() => editSchedule(schedule.id)}
                      >
                        编辑
                      </button>
                      <button
                        className="btn small danger"
                        type="button"
                        disabled={Boolean(busy)}
                        onClick={() => void deleteSchedule(schedule)}
                      >
                        删除
                      </button>
                    </>
                  ),
                },
              ]}
              rows={list}
              rowKey={(schedule) => schedule.id}
            />
          ) : (
            <div className="panel-body">
              <EmptyState title="还没有自动化" description="创建调度后 Agent 会按间隔执行" />
            </div>
          )}
        </Panel>
      )}
    </section>
  );
}
