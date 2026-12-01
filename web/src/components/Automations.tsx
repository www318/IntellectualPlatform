import { useCallback, useEffect, useState } from "react";

import { api } from "../api";
import { formatDateTime } from "../lib/format";
import type { AgentSchedule, AgentSummary, KnowledgeBase } from "../types";
import {
  BoundaryNote,
  CapabilityBadge,
  Dialog,
  EmptyState,
  ErrorLine,
  Field,
  PageHeader,
  Section,
  Skeleton,
  StatusChip,
} from "./ui";

const RISK_OPTIONS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"] as const;

const EMPTY_FORM = {
  name: "",
  agent_id: "",
  knowledge_base_id: "",
  question: "",
  interval_seconds: "3600",
  enabled: true,
  max_risk_level: "MEDIUM",
  allowed_tools: "",
};

function intervalLabel(seconds: number): string {
  if (seconds % 86400 === 0) return `${seconds / 86400} 天`;
  if (seconds % 3600 === 0) return `${seconds / 3600} 小时`;
  if (seconds % 60 === 0) return `${seconds / 60} 分钟`;
  return `${seconds} 秒`;
}

export function Automations({
  knowledgeBases,
  notify,
}: {
  knowledgeBases: KnowledgeBase[];
  notify: (message: string) => void;
}) {
  const [schedules, setSchedules] = useState<AgentSchedule[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<AgentSchedule | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<AgentSchedule | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [nextSchedules, nextAgents] = await Promise.all([api.agentSchedules(), api.agents()]);
      setSchedules(nextSchedules);
      setAgents(nextAgents);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "自动化加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function openCreate() {
    setEditing(null);
    setForm({
      ...EMPTY_FORM,
      agent_id: agents[0]?.id ?? "",
      knowledge_base_id: knowledgeBases[0]?.id ?? "",
    });
    setFormOpen(true);
  }

  function openEdit(schedule: AgentSchedule) {
    setEditing(schedule);
    setForm({
      name: schedule.name,
      agent_id: schedule.agent_id,
      knowledge_base_id: schedule.knowledge_base_id,
      question: schedule.question,
      interval_seconds: String(schedule.interval_seconds),
      enabled: schedule.enabled,
      max_risk_level: schedule.max_risk_level,
      allowed_tools: schedule.allowed_tools.join(", "),
    });
    setFormOpen(true);
  }

  async function save() {
    if (!form.name.trim() || !form.question.trim() || !form.agent_id || !form.knowledge_base_id) {
      notify("请填写名称、Agent、知识库与问题");
      return;
    }
    const interval = Number(form.interval_seconds);
    if (!Number.isFinite(interval) || interval < 60) {
      notify("间隔至少 60 秒");
      return;
    }
    const allowedTools = form.allowed_tools.split(",").map((item) => item.trim()).filter(Boolean);
    setBusy(true);
    try {
      if (editing) {
        await api.updateAgentSchedule(editing.id, {
          name: form.name.trim(),
          agent_id: form.agent_id,
          knowledge_base_id: form.knowledge_base_id,
          question: form.question.trim(),
          interval_seconds: interval,
          enabled: form.enabled,
          max_risk_level: form.max_risk_level as AgentSchedule["max_risk_level"],
          allowed_tools: allowedTools,
        });
        notify("自动化已更新");
      } else {
        await api.createAgentSchedule({
          name: form.name.trim(),
          agent_id: form.agent_id,
          knowledge_base_id: form.knowledge_base_id,
          question: form.question.trim(),
          interval_seconds: interval,
          enabled: form.enabled,
          max_risk_level: form.max_risk_level as AgentSchedule["max_risk_level"],
          allowed_tools: allowedTools,
        });
        notify("自动化已创建");
      }
      setFormOpen(false);
      await load();
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(schedule: AgentSchedule) {
    try {
      await api.updateAgentSchedule(schedule.id, { enabled: !schedule.enabled });
      notify(schedule.enabled ? "自动化已停用" : "自动化已启用");
      await load();
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "切换状态失败");
    }
  }

  async function runNow(schedule: AgentSchedule) {
    try {
      const result = await api.runAgentScheduleNow(schedule.id);
      notify(result.run_id ? `已触发运行 ${result.run_id.slice(0, 8)}` : "已触发运行");
      await load();
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "触发运行失败");
    }
  }

  async function remove() {
    if (!pendingDelete) return;
    setBusy(true);
    try {
      await api.deleteAgentSchedule(pendingDelete.id);
      notify("自动化已删除");
      setPendingDelete(null);
      await load();
    } catch (reason) {
      notify(reason instanceof Error ? reason.message : "删除失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="自动化"
        subtitle="按固定间隔重复执行 Agent 问题，并限制可用工具与最高风险级别。"
        badge={<CapabilityBadge state="partial" detail="调度定义可管理；执行依赖服务端 worker" />}
        actions={<button className="ipx-button is-primary" type="button" onClick={openCreate}>新建自动化</button>}
      />

      <BoundaryNote title="当前可用范围">
        支持调度定义的创建、编辑、启停、立即运行与删除，以及工具白名单和最高风险级别限制。实际触发依赖服务端调度 worker；页面不展示 worker 心跳。
      </BoundaryNote>

      {error ? <ErrorLine message={error} onRetry={() => void load()} /> : null}

      {loading ? (
        <Section title="调度列表"><Skeleton lines={6} /></Section>
      ) : schedules.length === 0 ? (
        <Section title="调度列表">
          <EmptyState
            title="还没有自动化"
            description="创建一个定时任务，让 Agent 按固定间隔重复回答同一个问题。"
            action={<button className="ipx-button is-primary" type="button" onClick={openCreate}>新建自动化</button>}
          />
        </Section>
      ) : (
        <div className="ipx-table-wrap">
          <table className="ipx-table">
            <thead>
              <tr>
                <th>名称</th>
                <th>Agent</th>
                <th>知识库</th>
                <th>间隔</th>
                <th>状态</th>
                <th>最近运行</th>
                <th>下次运行</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {schedules.map((schedule) => (
                <tr key={schedule.id}>
                  <td>
                    <span className="ipx-strong">{schedule.name}</span>
                    {schedule.last_error ? <div className="ipx-small">最近错误：{schedule.last_error}</div> : null}
                  </td>
                  <td>{schedule.agent_name ?? agents.find((agent) => agent.id === schedule.agent_id)?.name ?? "未知 Agent"}</td>
                  <td>{schedule.knowledge_base_name ?? knowledgeBases.find((kb) => kb.id === schedule.knowledge_base_id)?.name ?? "未知知识库"}</td>
                  <td>{intervalLabel(schedule.interval_seconds)}</td>
                  <td>
                    <StatusChip tone={schedule.enabled ? "ok" : "neutral"}>
                      {schedule.enabled ? "已启用" : "已停用"}
                    </StatusChip>
                  </td>
                  <td className="nowrap">{schedule.last_run_at ? formatDateTime(schedule.last_run_at) : "从未"}</td>
                  <td className="nowrap">{schedule.enabled ? formatDateTime(schedule.next_run_at) : "—"}</td>
                  <td>
                    <div className="ipx-inline">
                      <button className="ipx-button is-small" type="button" onClick={() => void runNow(schedule)}>运行</button>
                      <button className="ipx-button is-small" type="button" onClick={() => void toggle(schedule)}>
                        {schedule.enabled ? "停用" : "启用"}
                      </button>
                      <button className="ipx-button is-small" type="button" onClick={() => openEdit(schedule)}>编辑</button>
                      <button className="ipx-button is-small is-danger" type="button" onClick={() => setPendingDelete(schedule)}>删除</button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Dialog
        open={formOpen}
        title={editing ? "编辑自动化" : "新建自动化"}
        description="允许工具与最高风险级别会限制 Agent 在这个调度中的执行范围。"
        onClose={() => setFormOpen(false)}
        footer={
          <>
            <button className="ipx-button" type="button" onClick={() => setFormOpen(false)}>取消</button>
            <button className="ipx-button is-primary" type="button" disabled={busy} onClick={() => void save()}>
              {busy ? "保存中…" : editing ? "保存修改" : "创建自动化"}
            </button>
          </>
        }
      >
        <div className="ipx-form-grid">
          <Field label="名称">
            <input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} />
          </Field>
          <Field label="间隔（秒）" hint="至少 60 秒">
            <input type="number" min={60} value={form.interval_seconds} onChange={(event) => setForm({ ...form, interval_seconds: event.target.value })} />
          </Field>
          <Field label="Agent">
            <select value={form.agent_id} onChange={(event) => setForm({ ...form, agent_id: event.target.value })}>
              {agents.map((agent) => <option value={agent.id} key={agent.id}>{agent.name}</option>)}
            </select>
          </Field>
          <Field label="知识库">
            <select value={form.knowledge_base_id} onChange={(event) => setForm({ ...form, knowledge_base_id: event.target.value })}>
              {knowledgeBases.map((kb) => <option value={kb.id} key={kb.id}>{kb.name}</option>)}
            </select>
          </Field>
          <div className="full">
            <Field label="问题">
              <textarea rows={3} value={form.question} onChange={(event) => setForm({ ...form, question: event.target.value })} />
            </Field>
          </div>
          <Field label="最高风险级别">
            <select value={form.max_risk_level} onChange={(event) => setForm({ ...form, max_risk_level: event.target.value })}>
              {RISK_OPTIONS.map((risk) => <option value={risk} key={risk}>{risk}</option>)}
            </select>
          </Field>
          <Field label="允许工具" hint="逗号分隔；留空表示仅允许默认安全工具">
            <input value={form.allowed_tools} onChange={(event) => setForm({ ...form, allowed_tools: event.target.value })} placeholder="knowledge_search" />
          </Field>
          <div className="full">
            <label className="ipx-inline">
              <input type="checkbox" checked={form.enabled} onChange={(event) => setForm({ ...form, enabled: event.target.checked })} />
              <span>创建后立即启用</span>
            </label>
          </div>
        </div>
      </Dialog>

      <Dialog
        open={Boolean(pendingDelete)}
        title="删除自动化"
        description={pendingDelete ? `将删除「${pendingDelete.name}」的调度定义，已产生的运行记录不受影响。` : undefined}
        onClose={() => setPendingDelete(null)}
        footer={
          <>
            <button className="ipx-button" type="button" onClick={() => setPendingDelete(null)}>取消</button>
            <button className="ipx-button is-danger" type="button" disabled={busy} onClick={() => void remove()}>删除</button>
          </>
        }
      />
    </>
  );
}
