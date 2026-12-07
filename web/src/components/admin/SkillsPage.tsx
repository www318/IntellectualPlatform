import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDateTime, shortId } from "../../lib/format";
import type {
  AgentSummary,
  Department,
  Project,
  SkillCandidate,
  SkillCandidateSource,
  SkillDefinition,
  SkillEffectiveness,
  SkillEffectivenessRun,
  SkillPreview,
  SkillScope,
  SkillStatus,
  SkillVersion,
  SkillVersionEvaluation,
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
import { Button } from "../ui";

const SKILL_SCOPE_LABELS: Record<SkillScope, string> = {
  personal: "个人",
  agent: "Agent",
  department: "部门",
  enterprise: "企业",
  public: "公开",
  project: "项目",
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
  project_id: "",
  change_note: "",
};

const CANDIDATE_STATUS_LABELS: Record<SkillCandidate["status"], string> = {
  pending: "待评测",
  evaluated: "已评测",
  published: "已发布",
  rejected: "已拒绝",
  changes_requested: "要求修改",
};

function candidateTone(status: SkillCandidate["status"]): Tone {
  if (status === "published") return "ok";
  if (status === "rejected") return "bad";
  if (status === "evaluated") return "info";
  return "warn";
}

function formatRate(value: number | null | undefined): string {
  return value === null || value === undefined ? "样本不足" : `${(value * 100).toFixed(1)}%`;
}

function formatNumber(value: number | null | undefined, suffix = ""): string {
  return value === null || value === undefined ? "—" : `${value}${suffix}`;
}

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
  if (skill.scope === "project") {
    return skill.project_id ? `项目 ${shortId(skill.project_id)}` : "项目";
  }
  return "全租户";
}

export function SkillsPage({ notify }: { notify: Notify }) {
  const [skills, setSkills] = useState<SkillDefinition[]>([]);
  const [masterEnabled, setMasterEnabled] = useState(false);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [candidates, setCandidates] = useState<SkillCandidate[]>([]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<SkillFilter>("all");
  const [selectedId, setSelectedId] = useState("");
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [evaluations, setEvaluations] = useState<Record<number, SkillVersionEvaluation>>({});
  const [evaluatingVersion, setEvaluatingVersion] = useState<number | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingId, setEditingId] = useState("");
  const [form, setForm] = useState(EMPTY_SKILL_FORM);
  const [previewQuestion, setPreviewQuestion] = useState("");
  const [preview, setPreview] = useState<SkillPreview | null>(null);
  const [importJson, setImportJson] = useState("");
  const [candidateRunId, setCandidateRunId] = useState("");
  const [candidateBusy, setCandidateBusy] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [sourceOpenId, setSourceOpenId] = useState("");
  const [sourcesByCandidate, setSourcesByCandidate] = useState<
    Record<string, SkillCandidateSource[]>
  >({});
  const [effectivenessOpen, setEffectivenessOpen] = useState(false);
  const [effectivenessDays, setEffectivenessDays] = useState(30);
  const [effectiveness, setEffectiveness] = useState<SkillEffectiveness | null>(null);
  const [effectivenessRuns, setEffectivenessRuns] = useState<SkillEffectivenessRun[]>([]);
  const [effectivenessSkill, setEffectivenessSkill] = useState("");
  const [effectivenessBusy, setEffectivenessBusy] = useState(false);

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
      api.projects(100).then(setProjects),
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
        project_id: detail.project_id ?? "",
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
        project_id: form.scope === "project" ? form.project_id || null : null,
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
      const list = await api.skillVersions(skill.id);
      setVersions(list);
      setEvaluations({});
      const head = list.find((item) => item.version === skill.version);
      if (head) {
        const detail = await api.skillVersion(skill.id, head.version);
        if (detail.latest_evaluation) {
          setEvaluations({ [head.version]: detail.latest_evaluation });
        }
      }
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载版本历史失败");
    }
  }

  async function evaluateVersion(version: number) {
    if (!selectedSkill) return;
    setEvaluatingVersion(version);
    try {
      const result = await api.evaluateSkillVersion(selectedSkill.id, version);
      setEvaluations((current) => ({ ...current, [version]: result }));
      notify(result.verdict === "passed" ? `v${version} 验证通过` : `v${version} 验证未通过`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "验证失败");
    } finally {
      setEvaluatingVersion(null);
    }
  }

  async function toggleSources(candidateId: string) {
    if (sourceOpenId === candidateId) {
      setSourceOpenId("");
      return;
    }
    setSourceOpenId(candidateId);
    if (sourcesByCandidate[candidateId]) return;
    try {
      const sources = await api.listCandidateSources(candidateId);
      setSourcesByCandidate((current) => ({ ...current, [candidateId]: sources }));
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载来源失败");
    }
  }

  async function extractCandidates() {
    setExtracting(true);
    try {
      const result = await api.extractSkillCandidates({ limit: 1000 });
      await loadCandidates();
      notify(
        result.created > 0
          ? `已从交付事件生成 ${result.created} 个候选，新增 ${result.sources_added} 条来源`
          : `没有新的成功链路；检查了 ${result.events} 条事件`,
      );
    } catch (error) {
      notify(error instanceof Error ? error.message : "提取候选失败");
    } finally {
      setExtracting(false);
    }
  }

  async function loadEffectiveness(days = effectivenessDays, skillId = "") {
    setEffectivenessBusy(true);
    try {
      const [summary, runs] = await Promise.all([
        api.skillEffectiveness({ days, skill_id: skillId || undefined }),
        skillId
          ? api.skillEffectivenessRuns({ days, skill_id: skillId, limit: 50 })
          : Promise.resolve([]),
      ]);
      setEffectiveness(summary);
      setEffectivenessRuns(runs);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载效果观察失败");
    } finally {
      setEffectivenessBusy(false);
    }
  }

  async function openEffectiveness() {
    const next = !effectivenessOpen;
    setEffectivenessOpen(next);
    if (next && effectiveness === null) await loadEffectiveness();
  }

  async function selectEffectivenessSkill(skillId: string) {
    setEffectivenessSkill(skillId);
    await loadEffectiveness(effectivenessDays, skillId);
  }

  async function rollbackVersion(version: number) {
    if (!selectedSkill) return;
    if (!window.confirm(`回滚到 v${version}？会生成一个新版本，不会覆盖历史。`)) return;
    try {
      await api.rollbackSkill(selectedSkill.id, version);
      await loadSkills();
      const list = await api.skillVersions(selectedSkill.id);
      setVersions(list);
      const head = list[0];
      if (head) {
        const detail = await api.skillVersion(selectedSkill.id, head.version);
        setEvaluations(detail.latest_evaluation ? { [head.version]: detail.latest_evaluation } : {});
      }
      notify(`已回滚到 v${version}，生成了 v${list[0]?.version ?? version + 1}`);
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
    setCandidateBusy(candidate.id);
    try {
      await api.evaluateLearningCandidate(candidate.id);
      await loadCandidates();
      notify("候选已重新评测");
    } catch (error) {
      notify(error instanceof Error ? error.message : "评测失败");
    } finally {
      setCandidateBusy("");
    }
  }

  async function decideCandidate(
    candidate: SkillCandidate,
    decision: "publish" | "rejected" | "request_changes",
  ) {
    const labels = {
      publish: "审核说明（可选）",
      rejected: "拒绝原因",
      request_changes: "需要修改什么",
    } as const;
    const reason = window.prompt(labels[decision], "");
    if (reason === null) return;
    const publishScope = candidate.scope === "agent"
      || candidate.scope === "enterprise"
      || candidate.scope === "project"
      ? candidate.scope
      : "enterprise";
    setCandidateBusy(candidate.id);
    try {
      await api.decideLearningCandidate(candidate.id, {
        decision,
        reason,
        scope: publishScope,
      });
      await Promise.all([loadCandidates(), loadSkills()]);
      notify(
        decision === "publish"
          ? "候选已发布为技能新版本"
          : decision === "request_changes"
            ? "已要求修改"
            : "候选已拒绝",
      );
    } catch (error) {
      notify(error instanceof Error ? error.message : "审核失败");
    } finally {
      setCandidateBusy("");
    }
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="技能中心"
        subtitle="复用已审核的提示规范、工具组合与执行经验。"
        actions={
          <>
            <Button type="button" onClick={() => void openEffectiveness()}>
              {effectivenessOpen ? "收起效果观察" : "效果观察"}
            </Button>
            <PrimaryButton onClick={openCreate}>
              <Icon name="plus" size={15} />
              创建技能
            </PrimaryButton>
          </>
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
                versions.map((version) => {
                  const evaluation = evaluations[version.version];
                  const isHead = version.version === selectedSkill.version;
                  return (
                    <div className="cx-admin-card" key={version.id}>
                      <strong>
                        v{version.version} · {SKILL_STATUS_LABELS[version.status]}
                        {isHead ? " · 当前" : ""}
                      </strong>
                      <small>
                        {formatDateTime(version.created_at)} · {version.change_note || "无变更说明"}
                      </small>
                      <small>
                        指纹 {version.content_hash ? version.content_hash.slice(0, 12) : "—"}
                        {version.parent_version_id ? ` · 父版本 ${shortId(version.parent_version_id)}` : ""}
                      </small>
                      <div className="cx-admin-actions">
                        <StatePill
                          label={
                            evaluation
                              ? evaluation.verdict === "passed" ? "验证通过" : "验证未通过"
                              : version.validation_status === "passed" ? "已验证" : "待验证"
                          }
                          tone={
                            evaluation
                              ? evaluation.verdict === "passed" ? "ok" : "bad"
                              : version.validation_status === "passed" ? "ok" : "warn"
                          }
                        />
                        <button
                          className="cx-link"
                          type="button"
                          disabled={evaluatingVersion === version.version}
                          onClick={() => void evaluateVersion(version.version)}
                        >
                          {evaluatingVersion === version.version ? "验证中…" : "复验"}
                        </button>
                        {isHead ? null : (
                          <button
                            className="cx-link"
                            type="button"
                            onClick={() => void rollbackVersion(version.version)}
                          >
                            回滚
                          </button>
                        )}
                      </div>
                      {evaluation ? (
                        <small>
                          得分 {evaluation.score.toFixed(2)} · 权威记录以数据库为准；
                          关键检查：{Object.entries(evaluation.checks)
                            .filter(([, check]) => !check.advisory)
                            .map(([name, check]) => `${name}=${check.passed ? "通过" : "失败"}`)
                            .join("，")}
                        </small>
                      ) : null}
                    </div>
                  );
                })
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
              <Button type="submit">预览</Button>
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
                <Button type="button" onClick={() => void importSkills()}>导入</Button>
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
                  <Button type="button" onClick={() => void showVersions(selectedSkill)}>历史</Button>
                  <Button type="button" onClick={() => void toggleSkill(selectedSkill)}>
                    {selectedSkill.enabled ? "停用" : "启用"}
                  </Button>
                  <Button type="button" onClick={() => void deleteSkill(selectedSkill)}>删除</Button>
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
              <Button type="submit">生成候选</Button>
            </form>
            <div className="cx-admin-actions" style={{ marginTop: 8 }}>
              <Button type="button" disabled={extracting} onClick={() => void extractCandidates()}>
                {extracting ? "提取中…" : "从交付事件提取"}
              </Button>
            </div>
            <p className="cx-admin-note">
              提取只读真实交付事件：同项目至少两条完整 apply→commit→ci→merge 链路才会达到可发布置信度。
            </p>
            <div className="cx-stack-sm" style={{ marginTop: 12 }}>
              {candidates.slice(0, 6).map((candidate) => (
                <div className="cx-admin-card" key={candidate.id}>
                  <strong>{candidate.name}</strong>
                  <small>
                    score {candidate.score.toFixed(2)} · 置信度 {candidate.confidence?.toFixed(2) ?? "—"}
                    {" · "}{candidate.agent_name || "无 Agent"} · run {shortId(candidate.run_id ?? "")}
                  </small>
                  <small>
                    来源 {candidate.project_id ? `项目 ${shortId(candidate.project_id)}` : "租户级"}
                    {" · "}步骤 {candidate.steps?.length ?? 0}
                  </small>
                  <div className="cx-admin-actions">
                    <StatePill
                      label={CANDIDATE_STATUS_LABELS[candidate.status]}
                      tone={candidateTone(candidate.status)}
                    />
                    <button className="cx-link" type="button" onClick={() => void toggleSources(candidate.id)}>
                      {sourceOpenId === candidate.id ? "收起来源" : "来源"}
                    </button>
                    <button
                      className="cx-link"
                      type="button"
                      disabled={candidateBusy === candidate.id}
                      onClick={() => void evaluateCandidate(candidate)}
                    >
                      {candidateBusy === candidate.id ? "评测中…" : "评测"}
                    </button>
                    {candidate.status === "evaluated" ? (
                      <button
                        className="cx-link"
                        type="button"
                        disabled={candidateBusy === candidate.id}
                        onClick={() => void decideCandidate(candidate, "publish")}
                      >
                        批准
                      </button>
                    ) : null}
                    {candidate.status === "pending" || candidate.status === "evaluated" ? (
                      <button
                        className="cx-link"
                        type="button"
                        disabled={candidateBusy === candidate.id}
                        onClick={() => void decideCandidate(candidate, "request_changes")}
                      >
                        要求修改
                      </button>
                    ) : null}
                    {candidate.status !== "published" && candidate.status !== "rejected" ? (
                      <button
                        className="cx-link"
                        type="button"
                        disabled={candidateBusy === candidate.id}
                        onClick={() => void decideCandidate(candidate, "rejected")}
                      >
                        拒绝
                      </button>
                    ) : null}
                  </div>
                  {sourceOpenId === candidate.id ? (
                    <div className="cx-stack-sm">
                      {(sourcesByCandidate[candidate.id] ?? []).map((source) => (
                        <DataRow
                          key={source.id}
                          name={`${source.source_type} · ${shortId(source.source_id)}`}
                          detail={source.contribution || source.evidence_ref || "无补充说明"}
                        />
                      ))}
                      {(sourcesByCandidate[candidate.id] ?? []).length === 0 ? (
                        <EmptyHint>还没有来源记录。</EmptyHint>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ))}
              {candidates.length === 0 ? <EmptyHint>还没有学习候选。</EmptyHint> : null}
            </div>
          </ContentPanel>
        </div>
      </div>

      {effectivenessOpen ? (
        <ContentPanel
          title="技能效果观察"
          detail="只观察技能曝光后的运行结果，不作因果归因。"
          actions={
            <FilterTabs
              tabs={[
                { id: "7", label: "7 天" },
                { id: "30", label: "30 天" },
                { id: "90", label: "90 天" },
              ]}
              active={String(effectivenessDays)}
              onChange={(value) => {
                const days = Number(value);
                setEffectivenessDays(days);
                void loadEffectiveness(days, effectivenessSkill);
              }}
            />
          }
        >
          {effectiveness === null ? (
            <EmptyHint>{effectivenessBusy ? "正在读取观察指标…" : "点击加载观察指标。"}</EmptyHint>
          ) : (
            <div className="cx-stack-sm">
              <InsightBanner
                heading="归因边界"
                body={effectiveness.attribution.notes.join(" ")}
              />
              <FactList
                facts={[
                  {
                    label: "基线",
                    value: `未选择技能的 Run ${effectiveness.baseline.runs} 个 · 完成率 ${formatRate(effectiveness.baseline.completed_rate)}`,
                  },
                  {
                    label: "未计数",
                    value: `无快照 ${effectiveness.uncounted.runs_without_snapshot} · 无效快照 ${effectiveness.uncounted.invalid_snapshots} · 无 Token ${effectiveness.uncounted.runs_without_usage} · 非终态 ${effectiveness.uncounted.non_terminal_runs}`,
                  },
                  {
                    label: "样本门槛",
                    value: `终态 Run 少于 ${effectiveness.attribution.min_sample} 个时只展示计数，不展示比率`,
                  },
                ]}
              />
              {effectiveness.skills.length === 0 ? (
                <EmptyHint>当前时间窗内没有技能曝光记录。</EmptyHint>
              ) : (
                effectiveness.skills.map((entry) => (
                  <DataRow
                    key={`${entry.skill_id}:${entry.version}`}
                    name={`${entry.name} · v${entry.version}`}
                    detail={[
                      `曝光 ${entry.exposures}`,
                      `终态 ${entry.terminal_runs}`,
                      `完成率 ${formatRate(entry.completed_rate)}`,
                      `Token ${formatNumber(entry.avg_tokens)}`,
                      `耗时中位 ${formatNumber(entry.duration_ms_p50, "ms")}`,
                      `工具错误率 ${formatRate(entry.tool_error_rate)}`,
                      `较基线 ${entry.deltas_vs_baseline.completed_rate === null ? "不可比" : `${(entry.deltas_vs_baseline.completed_rate * 100).toFixed(1)}pp`}`,
                    ].join(" · ")}
                    state={entry.sufficient_sample ? "样本充足" : "样本不足"}
                    tone={entry.sufficient_sample ? "info" : "warn"}
                    action="样本 Run"
                    onAction={() => void selectEffectivenessSkill(entry.skill_id)}
                  />
                ))
              )}
              {effectivenessSkill ? (
                <div className="cx-stack-sm">
                  <p className="cx-admin-note">
                    Run 追溯 · {shortId(effectivenessSkill)}：只展示该技能出现在能力快照中的运行。
                  </p>
                  {effectivenessRuns.length === 0 ? (
                    <EmptyHint>没有可追溯的 Run。</EmptyHint>
                  ) : (
                    effectivenessRuns.map((run) => (
                      <DataRow
                        key={run.run_id}
                        name={`run ${shortId(run.run_id)} · ${run.status}`}
                        detail={[
                          run.terminal ? "终态" : "非终态",
                          `Token ${formatNumber(run.tokens)}`,
                          `工具错误 ${formatNumber(run.tool_errors)}`,
                          `曝光 ${run.skills.map((skill) => `${skill.name} v${skill.version}`).join("、") || "无"}`,
                        ].join(" · ")}
                      />
                    ))
                  )}
                </div>
              ) : null}
            </div>
          )}
        </ContentPanel>
      ) : null}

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
            {form.scope === "project" ? (
              <label>
                项目
                <select value={form.project_id} onChange={(event) => updateForm({ project_id: event.target.value })} required>
                  <option value="" disabled>选择项目</option>
                  {projects.map((project) => (
                    <option key={project.id} value={project.id}>{project.name}</option>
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
              <Button type="button" onClick={() => setEditorOpen(false)}>取消</Button>
              <Button variant="primary" type="submit">{editingId ? "保存新版本" : "创建技能"}</Button>
            </div>
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
