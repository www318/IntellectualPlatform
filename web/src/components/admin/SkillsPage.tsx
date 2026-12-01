import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDateTime, shortId } from "../../lib/format";
import type {
  AgentSummary,
  Department,
  SkillCandidate,
  SkillDefinition,
  SkillPreview,
  SkillScope,
  SkillStatus,
  SkillVersion,
} from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  FilterTabs,
  InsightBanner,
  PageHeader,
  PrimaryButton,
  SearchField,
  StatePill,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

const SKILL_SCOPE_LABELS: Record<SkillScope, string> = {
  personal: "个人",
  agent: "Agent",
  department: "部门",
  enterprise: "企业",
  public: "公开",
};

const SKILL_STATUS_LABELS: Record<SkillStatus, string> = {
  draft: "草稿",
  published: "已发布",
  archived: "已归档",
};

const STATUS_TONE: Record<SkillStatus, Tone> = {
  draft: "warn",
  published: "ok",
  archived: "neutral",
};

const EMPTY_SKILL_FORM = {
  name: "",
  description: "",
  content: "",
  enabled: true,
  scope: "enterprise" as SkillScope,
  status: "published" as SkillStatus,
  agent_id: "",
  department_id: "",
  change_note: "",
};

type SkillFilter = "all" | SkillStatus;

const FILTERS: { id: SkillFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "published", label: "已发布" },
  { id: "draft", label: "草稿" },
  { id: "archived", label: "已归档" },
];

function scopeLabel(skill: SkillDefinition): string {
  if (skill.scope === "personal") return skill.owner_email || "个人";
  if (skill.scope === "agent") return skill.agent_name || "Agent";
  if (skill.scope === "department") return skill.department_name || "部门";
  return "全租户";
}

export function SkillsPage({ notify }: { notify: Notify }) {
  const [skills, setSkills] = useState<SkillDefinition[]>([]);
  const [masterEnabled, setMasterEnabled] = useState(false);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [candidates, setCandidates] = useState<SkillCandidate[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<SkillFilter>("all");
  const [selectedId, setSelectedId] = useState("");
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingId, setEditingId] = useState("");
  const [form, setForm] = useState(EMPTY_SKILL_FORM);
  const [previewQuestion, setPreviewQuestion] = useState("");
  const [preview, setPreview] = useState<SkillPreview | null>(null);
  const [importJson, setImportJson] = useState("");
  const [candidateRunId, setCandidateRunId] = useState("");

  const loadSkills = useCallback(async () => {
    const result = await api.skills();
    setSkills(result.skills);
    setMasterEnabled(result.master_enabled);
  }, []);

  const loadCandidates = useCallback(async () => {
    setCandidates(await api.learningCandidates(undefined, 50));
  }, []);

  useEffect(() => {
    void Promise.all([
      loadSkills(),
      api.departments().then(setDepartments),
      api.agents().then(setAgents),
      loadCandidates(),
    ]).catch((error: unknown) => notify(error instanceof Error ? error.message : "加载技能失败"));
  }, [loadCandidates, loadSkills, notify]);

  const visible = useMemo(() => {
    const keyword = query.trim().toLocaleLowerCase();
    return skills.filter((skill) => {
      const matches = keyword.length === 0
        || `${skill.name} ${skill.description} ${skill.scope}`.toLocaleLowerCase().includes(keyword);
      return matches && (filter === "all" || skill.status === filter);
    });
  }, [filter, query, skills]);

  const selectedSkill = skills.find((skill) => skill.id === selectedId) ?? visible[0] ?? null;

  function updateForm(patch: Partial<typeof EMPTY_SKILL_FORM>) {
    setForm((current) => ({ ...current, ...patch }));
  }

  function resetForm() {
    setEditingId("");
    setForm(EMPTY_SKILL_FORM);
  }

  function openCreate() {
    resetForm();
    setEditorOpen(true);
  }

  async function startEdit(skill: SkillDefinition) {
    try {
      const detail = await api.skill(skill.id);
      setEditingId(detail.id);
      setForm({
        name: detail.name,
        description: detail.description,
        content: detail.content ?? "",
        enabled: detail.enabled,
        scope: detail.scope,
        status: detail.status,
        agent_id: detail.agent_id ?? "",
        department_id: detail.department_id ?? "",
        change_note: "",
      });
      setEditorOpen(true);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载技能失败");
    }
  }

  async function saveSkill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const payload = {
        name: form.name.trim(),
        description: form.description.trim(),
        content: form.content,
        enabled: form.enabled,
        scope: form.scope,
        status: form.status,
        agent_id: form.scope === "agent" ? form.agent_id || null : null,
        department_id: form.scope === "department" ? form.department_id || null : null,
        change_note: form.change_note.trim(),
      };
      if (editingId) await api.updateSkill(editingId, payload);
      else await api.createSkill(payload);
      resetForm();
      setEditorOpen(false);
      await loadSkills();
      notify(editingId ? "技能已更新" : "技能已创建");
    } catch (error) {
      notify(error instanceof Error ? error.message : "保存技能失败");
    }
  }

  async function toggleSkill(skill: SkillDefinition) {
    try {
      await api.updateSkill(skill.id, { enabled: !skill.enabled });
      await loadSkills();
      notify(skill.enabled ? "技能已停用" : "技能已启用");
    } catch (error) {
      notify(error instanceof Error ? error.message : "更新技能失败");
    }
  }

  async function deleteSkill(skill: SkillDefinition) {
    if (!window.confirm(`删除技能「${skill.name}」？版本历史会一并删除。`)) return;
    try {
      await api.deleteSkill(skill.id);
      if (selectedId === skill.id) {
        setSelectedId("");
        setVersions([]);
      }
      await loadSkills();
      notify("技能已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除技能失败");
    }
  }

  async function showVersions(skill: SkillDefinition) {
    try {
      setSelectedId(skill.id);
      setVersions(await api.skillVersions(skill.id));
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载版本历史失败");
    }
  }

  async function rollbackVersion(version: number) {
    if (!selectedSkill) return;
    if (!window.confirm(`回滚到 v${version}？会生成一个新版本，不会覆盖历史。`)) return;
    try {
      await api.rollbackSkill(selectedSkill.id, version);
      await loadSkills();
      setVersions(await api.skillVersions(selectedSkill.id));
      notify(`已回滚到 v${version}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "回滚失败");
    }
  }

  async function runPreview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      setPreview(
        await api.previewSkills({
          question: previewQuestion,
          agent_id: form.agent_id || undefined,
          limit: 10,
        }),
      );
    } catch (error) {
      notify(error instanceof Error ? error.message : "预览失败");
    }
  }

  async function exportSkills() {
    try {
      const data = await api.exportSkills();
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "ipx-skills.json";
      anchor.click();
      URL.revokeObjectURL(url);
      notify(`已导出 ${data.skills.length} 个技能`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "导出失败");
    }
  }

  async function importSkills() {
    try {
      const parsed = JSON.parse(importJson) as { skills?: Record<string, unknown>[] } | Record<string, unknown>[];
      const items = Array.isArray(parsed) ? parsed : parsed.skills;
      if (!Array.isArray(items) || items.length === 0) throw new Error("没有可导入的 skills");
      const result = await api.importSkills(items);
      setImportJson("");
      await loadSkills();
      notify(`导入完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "导入失败");
    }
  }

  async function createCandidate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    try {
      const result = await api.createLearningCandidate(candidateRunId.trim());
      setCandidateRunId("");
      await loadCandidates();
      notify(result.created ? "学习候选已生成并评测" : "该运行已存在候选");
    } catch (error) {
      notify(error instanceof Error ? error.message : "生成候选失败");
    }
  }

  async function evaluateCandidate(candidate: SkillCandidate) {
    try {
      await api.evaluateLearningCandidate(candidate.id);
      await loadCandidates();
      notify("候选已重新评测");
    } catch (error) {
      notify(error instanceof Error ? error.message : "评测失败");
    }
  }

  async function decideCandidate(candidate: SkillCandidate, decision: "approved" | "rejected") {
    const reason = window.prompt(decision === "approved" ? "审核说明（可选）" : "拒绝原因", "");
    if (reason === null) return;
    try {
      await api.decideLearningCandidate(candidate.id, {
        decision,
        reason,
        scope: candidate.scope === "enterprise" ? "enterprise" : "agent",
      });
      await Promise.all([loadCandidates(), loadSkills()]);
      notify(decision === "approved" ? "候选已发布为 learned 技能" : "候选已拒绝");
    } catch (error) {
      notify(error instanceof Error ? error.message : "审核失败");
    }
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="技能中心"
        subtitle="复用已审核的提示规范、工具组合与执行经验。"
        actions={
          <PrimaryButton onClick={openCreate}>
            <Icon name="plus" size={15} />
            创建技能
          </PrimaryButton>
        }
      />

      <InsightBanner
        heading="智能推荐"
        body="根据当前任务和权限，为你推荐合适的技能。"
        action="查看规则"
        onAction={() => notify("推荐规则：按词法匹配度、作用域与最近使用效果排序；需审核通过后才会进入执行。")}
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="技能目录"
            detail="查看适用范围、版本和执行效果。"
            actions={
              <>
                <span className="cx-admin-count">显示 {visible.length} / {skills.length} 个</span>
                <button className="cx-link" type="button" onClick={() => void exportSkills()}>导出</button>
                <StatePill label={masterEnabled ? "总开关开" : "总开关关"} tone={masterEnabled ? "ok" : "neutral"} />
              </>
            }
          >
            <SearchField value={query} onChange={setQuery} placeholder="搜索技能或触发词" />
            <FilterTabs tabs={FILTERS} active={filter} onChange={setFilter} />
            <ul className="cx-admin-list">
              {visible.map((skill) => (
                <li key={skill.id} className={selectedSkill?.id === skill.id ? "is-active" : undefined}>
                  <DataRow
                    name={skill.name}
                    detail={`${SKILL_SCOPE_LABELS[skill.scope]} · v${skill.version} · ${skill.description || "无描述"}`}
                    state={SKILL_STATUS_LABELS[skill.status]}
                    tone={STATUS_TONE[skill.status]}
                    action="选择"
                    onAction={() => setSelectedId(skill.id)}
                  />
                </li>
              ))}
              {visible.length === 0 ? (
                <EmptyHint>{skills.length === 0 ? "还没有技能，点击右上角创建。" : "没有匹配的技能。"}</EmptyHint>
              ) : null}
            </ul>
          </ContentPanel>

          <ContentPanel
            title={`版本历史${selectedSkill ? ` · ${selectedSkill.name}` : ""}`}
            detail="回滚会生成新版本，历史版本保持不变。"
          >
            <div className="cx-stack-sm">
              {selectedSkill === null || versions.length === 0 ? (
                <EmptyHint>{selectedSkill ? "暂无版本记录。" : "选择技能查看版本。"}</EmptyHint>
              ) : (
                versions.map((version) => (
                  <DataRow
                    key={version.id}
                    name={`v${version.version} · ${SKILL_STATUS_LABELS[version.status]}`}
                    detail={`${formatDateTime(version.created_at)} · ${version.change_note || "无变更说明"}`}
                    action={version.version === selectedSkill.version ? undefined : "回滚"}
                    onAction={() => void rollbackVersion(version.version)}
                  />
                ))
              )}
            </div>
          </ContentPanel>

          <ContentPanel title="匹配预览" detail="输入问题，查看会命中哪些技能。">
            <form className="inline-form" onSubmit={runPreview}>
              <input
                value={previewQuestion}
                onChange={(event) => setPreviewQuestion(event.target.value)}
                placeholder="输入问题，预览会命中哪些技能"
                required
              />
              <button className="button subtle" type="submit">预览</button>
            </form>
            {preview === null ? (
              <EmptyHint>还没有预览结果。</EmptyHint>
            ) : (
              <div className="cx-stack-sm">
                {preview.matches.map((match) => (
                  <DataRow
                    key={match.id}
                    name={match.name}
                    detail={`${SKILL_SCOPE_LABELS[match.scope]} · v${match.version} · ${match.description || "无描述"}`}
                    state={`score ${match.score}`}
                    tone="info"
                  />
                ))}
                {preview.matches.length === 0 ? <EmptyHint>没有命中的技能。</EmptyHint> : null}
              </div>
            )}
            <details className="agent-create" style={{ marginTop: 14 }}>
              <summary>导入技能 JSON</summary>
              <textarea
                className="skill-import"
                rows={6}
                value={importJson}
                onChange={(event) => setImportJson(event.target.value)}
                placeholder='粘贴导出内容：{"skills":[...]}'
              />
              <div className="workflow-actions">
                <button className="button subtle" type="button" onClick={() => void importSkills()}>导入</button>
              </div>
            </details>
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="技能详情" detail="先查看能力与边界，再启动操作。">
            {selectedSkill === null ? (
              <EmptyHint>在左侧选择技能。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "作用域", value: scopeLabel(selectedSkill) },
                    { label: "版本", value: `v${selectedSkill.version}` },
                    { label: "状态", value: <StatePill label={SKILL_STATUS_LABELS[selectedSkill.status]} tone={STATUS_TONE[selectedSkill.status]} /> },
                    { label: "来源", value: selectedSkill.source },
                    { label: "启用", value: selectedSkill.enabled ? "是" : "否" },
                    { label: "更新", value: formatDateTime(selectedSkill.updated_at) },
                  ]}
                />
                <div className="cx-admin-actions">
                  <PrimaryButton onClick={() => void startEdit(selectedSkill)}>编辑</PrimaryButton>
                  <button className="cx-secondary-button" type="button" onClick={() => void showVersions(selectedSkill)}>历史</button>
                  <button className="cx-secondary-button" type="button" onClick={() => void toggleSkill(selectedSkill)}>
                    {selectedSkill.enabled ? "停用" : "启用"}
                  </button>
                  <button className="cx-secondary-button" type="button" onClick={() => void deleteSkill(selectedSkill)}>删除</button>
                </div>
                <p className="cx-admin-note">{selectedSkill.description || "无描述"}</p>
              </>
            )}
          </ContentPanel>

          <ContentPanel title="技能建议" detail="从成功任务提炼候选技能，需审核后才可发布。">
            <ul className="cx-aside-facts">
              <li>从成功任务提炼候选技能</li>
              <li>需审核后才可发布</li>
              <li>版本可回滚</li>
            </ul>
            <form className="inline-form" onSubmit={createCandidate} style={{ marginTop: 12 }}>
              <input
                value={candidateRunId}
                onChange={(event) => setCandidateRunId(event.target.value)}
                placeholder="Agent run UUID"
                required
              />
              <button className="button subtle" type="submit">生成候选</button>
            </form>
            <div className="cx-stack-sm" style={{ marginTop: 12 }}>
              {candidates.slice(0, 4).map((candidate) => (
                <div className="cx-admin-card" key={candidate.id}>
                  <strong>{candidate.name}</strong>
                  <small>
                    score {candidate.score.toFixed(2)} · {candidate.agent_name || "无 Agent"} · run {shortId(candidate.run_id)}
                  </small>
                  <div className="cx-admin-actions">
                    <StatePill label={candidate.status} tone={candidate.status === "published" ? "ok" : candidate.status === "rejected" ? "bad" : "warn"} />
                    <button className="cx-link" type="button" onClick={() => void evaluateCandidate(candidate)}>评测</button>
                    {candidate.status === "evaluated" ? (
                      <button className="cx-link" type="button" onClick={() => void decideCandidate(candidate, "approved")}>批准</button>
                    ) : null}
                    {candidate.status !== "published" ? (
                      <button className="cx-link" type="button" onClick={() => void decideCandidate(candidate, "rejected")}>拒绝</button>
                    ) : null}
                  </div>
                </div>
              ))}
              {candidates.length === 0 ? <EmptyHint>还没有学习候选。</EmptyHint> : null}
            </div>
          </ContentPanel>
        </div>
      </div>

      {editorOpen ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={saveSkill}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">技能</span>
                <h2>{editingId ? "编辑技能" : "创建技能"}</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setEditorOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <div className="ds-grid">
              <label>
                名称
                <input
                  value={form.name}
                  onChange={(event) => updateForm({ name: event.target.value })}
                  required
                  minLength={2}
                  maxLength={120}
                  placeholder="policy-answer"
                />
              </label>
              <label>
                作用域
                <select value={form.scope} onChange={(event) => updateForm({ scope: event.target.value as SkillScope })}>
                  {(Object.keys(SKILL_SCOPE_LABELS) as SkillScope[]).map((scope) => (
                    <option key={scope} value={scope}>{SKILL_SCOPE_LABELS[scope]}</option>
                  ))}
                </select>
              </label>
            </div>
            <label>
              描述
              <input
                value={form.description}
                onChange={(event) => updateForm({ description: event.target.value })}
                maxLength={500}
                placeholder="用于词法匹配的触发描述"
              />
            </label>
            {form.scope === "agent" ? (
              <label>
                Agent
                <select value={form.agent_id} onChange={(event) => updateForm({ agent_id: event.target.value })} required>
                  <option value="" disabled>选择 Agent</option>
                  {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
                </select>
              </label>
            ) : null}
            {form.scope === "department" ? (
              <label>
                部门
                <select value={form.department_id} onChange={(event) => updateForm({ department_id: event.target.value })} required>
                  <option value="" disabled>选择部门</option>
                  {departments.map((department) => (
                    <option key={department.id} value={department.id}>{department.name}</option>
                  ))}
                </select>
              </label>
            ) : null}
            <label>
              内容
              <textarea
                className="skill-content"
                rows={9}
                required
                value={form.content}
                onChange={(event) => updateForm({ content: event.target.value })}
                placeholder={"# 回答规范\n\n- 先给结论\n- 数字必须与原文一致"}
              />
            </label>
            <div className="ds-grid">
              <label>
                状态
                <select value={form.status} onChange={(event) => updateForm({ status: event.target.value as SkillStatus })}>
                  {(Object.keys(SKILL_STATUS_LABELS) as SkillStatus[]).map((status) => (
                    <option key={status} value={status}>{SKILL_STATUS_LABELS[status]}</option>
                  ))}
                </select>
              </label>
              <label>
                变更说明
                <input
                  value={form.change_note}
                  onChange={(event) => updateForm({ change_note: event.target.value })}
                  maxLength={500}
                  placeholder="例如：增加表格规则"
                />
              </label>
            </div>
            <div className="bind-checks">
              <label>
                <input type="checkbox" checked={form.enabled} onChange={(event) => updateForm({ enabled: event.target.checked })} />
                启用
              </label>
            </div>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setEditorOpen(false)}>取消</button>
              <button className="button primary" type="submit">{editingId ? "保存新版本" : "创建技能"}</button>
            </div>
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
