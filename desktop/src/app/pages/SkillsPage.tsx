import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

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
  SkillStatus,
  SkillVersion,
  SkillVersionEvaluation,
} from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { goBack } from "../router";
import { Button, EmptyState, ErrorState, Input, Insight, LoadingState, PageHead, Panel, Select, StatsRow, Tabs, Textarea } from "../ui";
import { ContextWorkspaceNav } from "../ContextWorkspaceNav";

type SkillFilter = "all" | SkillStatus;

const SKILL_SCOPES = ["enterprise", "department", "agent", "personal", "public", "project"] as const;
const SKILL_SCOPE_LABEL: Record<string, string> = {
  enterprise: "企业",
  department: "部门",
  agent: "Agent",
  personal: "个人",
  public: "公开",
  project: "项目",
};

const FILTERS: { id: SkillFilter; label: string }[] = [
  { id: "all", label: "全部" },
  { id: "published", label: "已发布" },
  { id: "draft", label: "草稿" },
  { id: "archived", label: "已归档" },
];

const SKILL_STATUS: Record<string, { label: string; tone: string }> = {
  draft: { label: "草稿", tone: "" },
  published: { label: "已发布", tone: "ok" },
  archived: { label: "已归档", tone: "" },
};

const CANDIDATE_STATUS: Record<SkillCandidate["status"], { label: string; tone: string }> = {
  pending: { label: "待评测", tone: "warn" },
  evaluated: { label: "已评测", tone: "brand" },
  published: { label: "已发布", tone: "ok" },
  rejected: { label: "已拒绝", tone: "danger" },
  changes_requested: { label: "要求修改", tone: "warn" },
};

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function formatRate(value: number | null | undefined): string {
  return value === null || value === undefined ? "样本不足" : `${(value * 100).toFixed(1)}%`;
}

function formatNumber(value: number | null | undefined, suffix = ""): string {
  return value === null || value === undefined ? "—" : `${value}${suffix}`;
}

function scopeLabel(skill: SkillDefinition): string {
  if (skill.scope === "project") {
    return `项目${skill.project_id ? ` · ${skill.project_id.slice(0, 8)}` : ""}`;
  }
  const target = skill.agent_name || skill.department_name || skill.owner_email;
  return `${SKILL_SCOPE_LABEL[skill.scope] ?? skill.scope}${target ? ` · ${target}` : ""}`;
}

function skillStatusChip(status: string) {
  const meta = SKILL_STATUS[status] ?? { label: status || "未知", tone: "" };
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

function candidateStatusChip(status: SkillCandidate["status"]) {
  const meta = CANDIDATE_STATUS[status];
  return <span className={`chip${meta.tone ? ` ${meta.tone}` : ""}`}>{meta.label}</span>;
}

/**
 * 技能库。
 *
 * 列表/详情/版本/预览/候选/导入导出全部用原生 JSX 渲染；React 负责
 * 选中态、按需加载与请求。技能保存是"版本 +1"语义，所以保存后必须重读详情
 * 与列表，否则编辑器里的版本说明会落后一版。
 */
export function SkillsPage() {
  const [skills, setSkills] = useState<SkillDefinition[]>([]);
  const [agents, setAgents] = useState<AgentSummary[]>([]);
  const [departments, setDepartments] = useState<Department[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [masterEnabled, setMasterEnabled] = useState(true);
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<SkillFilter>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<SkillDefinition | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editorId, setEditorId] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [preview, setPreview] = useState<SkillPreview | null>(null);
  const [previewQuery, setPreviewQuery] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [candidates, setCandidates] = useState<SkillCandidate[]>([]);
  const [candidatesOpen, setCandidatesOpen] = useState(false);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [candidateBusy, setCandidateBusy] = useState<string | null>(null);
  const [candidateRunId, setCandidateRunId] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [sources, setSources] = useState<Record<string, SkillCandidateSource[]>>({});
  const [sourceOpenId, setSourceOpenId] = useState<string | null>(null);
  const [evaluations, setEvaluations] = useState<Record<number, SkillVersionEvaluation>>({});
  const [versionBusy, setVersionBusy] = useState<number | null>(null);
  const [effectivenessOpen, setEffectivenessOpen] = useState(false);
  const [effectivenessDays, setEffectivenessDays] = useState(30);
  const [effectiveness, setEffectiveness] = useState<SkillEffectiveness | null>(null);
  const [effectivenessRuns, setEffectivenessRuns] = useState<SkillEffectivenessRun[]>([]);
  const [effectivenessSkill, setEffectivenessSkill] = useState("");
  const [effectivenessBusy, setEffectivenessBusy] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [packageBusy, setPackageBusy] = useState(false);

  const searchRef = useRef<HTMLInputElement | null>(null);
  const previewInputRef = useRef<HTMLInputElement | null>(null);
  const packageInputRef = useRef<HTMLInputElement | null>(null);
  const reasonRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});

  const loadList = useCallback(async (alive: () => boolean = () => true) => {
    try {
      const [list, agentList, departmentList, projectList] = await Promise.all([
        client.request<{ scope: string; master_enabled: boolean; skills: SkillDefinition[] }>("/skills"),
        client.request<AgentSummary[]>("/agents"),
        client.request<Department[]>("/departments"),
        client.request<Project[]>("/projects?limit=100"),
      ]);
      if (!alive()) return;
      setSkills(list.skills ?? []);
      setMasterEnabled(Boolean(list.master_enabled));
      setAgents(agentList);
      setDepartments(departmentList);
      setProjects(projectList);
      setError(null);
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    }
  }, []);

  const loadDetail = useCallback(async (skillId: string) => {
    setDetailLoading(true);
    try {
      const row = await client.request<SkillDefinition>(`/skills/${encodeURIComponent(skillId)}`);
      setDetail(row);
    } catch (cause) {
      setDetail(null);
      setError(messageOf(cause));
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void loadList(() => live);
    return () => {
      live = false;
    };
  }, [loadList]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    void loadDetail(selectedId);
  }, [selectedId, loadDetail]);

  async function loadVersions(skillId: string) {
    try {
      const rows = await client.request<SkillVersion[]>(
        `/skills/${encodeURIComponent(skillId)}/versions`,
      );
      setVersions(rows);
      setEvaluations({});
      const head = skills.find((item) => item.id === skillId);
      const headVersion = head ? rows.find((item) => item.version === head.version) : rows[0];
      if (headVersion) {
        const detail = await client.request<{ latest_evaluation?: SkillVersionEvaluation }>(
          `/skills/${encodeURIComponent(skillId)}/versions/${headVersion.version}`,
        );
        if (detail.latest_evaluation) {
          setEvaluations({ [headVersion.version]: detail.latest_evaluation });
        }
      }
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  async function loadCandidates() {
    setCandidatesLoading(true);
    try {
      const rows = await client.request<SkillCandidate[]>("/learning/candidates?limit=50");
      setCandidates(rows);
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setCandidatesLoading(false);
    }
  }

  async function saveSkill(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const skillId = text("skill_id");
    const payload = {
      name: text("name"),
      description: text("description"),
      content: text("content"),
      enabled: data.get("enabled") === "on",
      scope: (text("scope") || "agent") as SkillDefinition["scope"],
      status: (text("status") || "draft") as SkillDefinition["status"],
      change_note: text("change_note"),
      agent_id: text("agent_id") || null,
      department_id: text("department_id") || null,
      project_id: text("project_id") || null,
    };
    if (!payload.name || !payload.content) {
      toast("请填写技能名称与内容", "warn");
      return;
    }
    setBusy("save");
    try {
      if (skillId) {
        await client.request(`/skills/${encodeURIComponent(skillId)}`, {
          method: "PATCH",
          body: payload,
        });
        toast("技能已保存（版本 +1）", "ok");
        await loadDetail(skillId);
      } else {
        const created = await client.request<SkillDefinition>("/skills", {
          method: "POST",
          body: payload,
        });
        toast("技能已创建", "ok");
        setSelectedId(created.id);
        setEditorId(created.id);
      }
      setEditorOpen(false);
      await loadList();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function runPreview() {
    const question = (previewInputRef.current?.value ?? previewQuery).trim();
    if (!question) {
      toast("先填写一个问题", "warn");
      return;
    }
    setPreviewQuery(question);
    setBusy("preview");
    try {
      const payload = await client.request<SkillPreview>("/skills/preview", {
        method: "POST",
        body: { question, limit: 5 },
      });
      setPreview(payload);
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function exportSkills() {
    try {
      const payload = await client.request<Record<string, unknown>>("/skills/export");
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "ipx-skills.json";
      link.click();
      URL.revokeObjectURL(url);
    } catch (cause) {
      toast(messageOf(cause), "error");
    }
  }

  async function importPackage(fileList: FileList) {
    const files = await Promise.all(
      Array.from(fileList).map(async (file) => {
        const relative =
          (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
        return { path: relative, content: await file.text() };
      }),
    );
    if (files.length === 0) return;
    const totalKb = Math.max(1, Math.round(files.reduce((sum, file) => sum + file.content.length, 0) / 1024));
    if (
      !window.confirm(
        `将读取 ${files.length} 个文件（约 ${totalKb} KB），并把文本内容发送到服务端用于校验与导入。` +
          "不会执行脚本或安装依赖。继续？",
      )
    ) {
      return;
    }
    setPackageBusy(true);
    try {
      const payload = { files, scope: "personal", status: "draft" };
      const preview = await client.request<{
        valid: boolean;
        errors: string[];
        warnings: string[];
        name: string;
        files: unknown[];
      }>("/skills/package/preview", { method: "POST", body: payload });
      if (!preview.valid) {
        toast(`技能包校验失败：${preview.errors.join("；")}`, "error");
        return;
      }
      const warning = preview.warnings.length ? `\n\n提示：${preview.warnings.join("；")}` : "";
      if (
        !window.confirm(
          `技能 ${preview.name}（${preview.files.length} 个文件）校验通过。${warning}\n\n导入为个人草稿？`,
        )
      ) {
        return;
      }
      await client.request("/skills/package/import", {
        method: "POST",
        body: { ...payload, change_note: "local SKILL.md package" },
      });
      toast("技能包已导入为个人草稿", "ok");
      await loadList();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setPackageBusy(false);
    }
  }

  async function decideCandidate(
    candidateId: string,
    decision: "publish" | "rejected" | "request_changes",
  ) {
    if (candidateBusy) return;
    const candidate = candidates.find((item) => item.id === candidateId);
    const scope = candidate && ["agent", "enterprise", "project"].includes(candidate.scope)
      ? candidate.scope
      : "enterprise";
    setCandidateBusy(candidateId);
    try {
      const reason = reasonRefs.current[candidateId]?.value ?? "";
      await client.request(`/learning/candidates/${encodeURIComponent(candidateId)}/decision`, {
        method: "POST",
        body: { decision, reason, scope },
      });
      toast(
        decision === "publish"
          ? "候选已发布为技能新版本"
          : decision === "request_changes"
            ? "已要求修改"
            : "候选技能已拒绝",
        "ok",
      );
      await loadCandidates();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setCandidateBusy(null);
    }
  }

  function generateCandidate() {
    const runId = candidateRunId.trim();
    if (!runId) {
      toast("先填写一次已完成运行的 ID", "warn");
      return;
    }
    setCandidateBusy("new");
    void client
      .request<{ created: boolean }>("/learning/candidates", {
        method: "POST",
        body: { run_id: runId },
      })
      .then(async (result) => {
        setCandidateRunId("");
        await loadCandidates();
        toast(result.created ? "候选已生成并评测" : "该运行已存在候选", "ok");
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setCandidateBusy(null));
  }

  function extractCandidates() {
    setExtracting(true);
    void client
      .request<{ created: number; sources_added: number; events: number }>(
        "/learning/candidates/extract",
        { method: "POST", body: { limit: 1000 } },
      )
      .then(async (result) => {
        await loadCandidates();
        toast(
          result.created > 0
            ? `从交付事件生成 ${result.created} 个候选，新增 ${result.sources_added} 条来源`
            : `没有新的成功链路；检查了 ${result.events} 条事件`,
          "ok",
        );
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setExtracting(false));
  }

  function toggleSources(candidateId: string) {
    if (sourceOpenId === candidateId) {
      setSourceOpenId(null);
      return;
    }
    setSourceOpenId(candidateId);
    if (sources[candidateId]) return;
    void client
      .request<SkillCandidateSource[]>(`/learning/candidates/${encodeURIComponent(candidateId)}/sources`)
      .then((rows) => setSources((current) => ({ ...current, [candidateId]: rows })))
      .catch((cause: unknown) => toast(messageOf(cause), "error"));
  }

  function evaluateVersion(version: number) {
    if (!selectedId) return;
    setVersionBusy(version);
    void client
      .request<SkillVersionEvaluation>(
        `/skills/${encodeURIComponent(selectedId)}/versions/${version}/evaluate`,
        { method: "POST" },
      )
      .then((result) => {
        setEvaluations((current) => ({ ...current, [version]: result }));
        toast(result.verdict === "passed" ? `v${version} 验证通过` : `v${version} 验证未通过`, result.verdict === "passed" ? "ok" : "warn");
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setVersionBusy(null));
  }

  async function loadEffectiveness(days = effectivenessDays, skillId = "") {
    setEffectivenessBusy(true);
    try {
      const [summary, runs] = await Promise.all([
        client.request<SkillEffectiveness>(`/skills/effectiveness?days=${days}${skillId ? `&skill_id=${encodeURIComponent(skillId)}` : ""}`),
        skillId
          ? client.request<SkillEffectivenessRun[]>(`/skills/effectiveness/runs?days=${days}&limit=50&skill_id=${encodeURIComponent(skillId)}`)
          : Promise.resolve([]),
      ]);
      setEffectiveness(summary);
      setEffectivenessRuns(runs);
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setEffectivenessBusy(false);
    }
  }

  function toggleEffectiveness() {
    const next = !effectivenessOpen;
    setEffectivenessOpen(next);
    if (next && effectiveness === null) void loadEffectiveness();
  }

  function toggleSkill(id: string) {
    const skill = skills.find((item) => item.id === id);
    setBusy(id);
    void client
      .request(`/skills/${encodeURIComponent(id)}`, {
        method: "PATCH",
        body: { enabled: !(skill?.enabled ?? true) },
      })
      .then(() => loadList())
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setBusy(null));
  }

  function deleteSkill(id: string) {
    setBusy(id);
    void client
      .request(`/skills/${encodeURIComponent(id)}`, { method: "DELETE" })
      .then(async () => {
        toast("技能已删除", "ok");
        if (selectedId === id) setSelectedId(null);
        await loadList();
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setBusy(null));
  }

  function toggleVersions() {
    if (!selectedId) return;
    if (!versionsOpen) void loadVersions(selectedId);
    setVersionsOpen((open) => !open);
  }

  function rollback(version: number) {
    if (!selectedId) return;
    setBusy("rollback");
    void client
      .request(`/skills/${encodeURIComponent(selectedId)}/rollback`, {
        method: "POST",
        body: { version, change_note: `回滚到 v${version}` },
      })
      .then(async () => {
        toast(`已回滚到 v${version}`, "ok");
        await loadDetail(selectedId);
        await loadVersions(selectedId);
        await loadList();
      })
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setBusy(null));
  }

  function evaluateCandidate(id: string) {
    setCandidateBusy(id);
    void client
      .request(`/learning/candidates/${encodeURIComponent(id)}/evaluate`, { method: "POST" })
      .then(() => loadCandidates())
      .catch((cause: unknown) => toast(messageOf(cause), "error"))
      .finally(() => setCandidateBusy(null));
  }

  function toggleCandidates() {
    if (!candidatesOpen) void loadCandidates();
    setCandidatesOpen((open) => !open);
  }

  function closeEditor() {
    setEditorOpen(false);
    setPreviewOpen(false);
    setImportOpen(false);
    setVersionsOpen(false);
  }

  async function importSkills(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const payload = String(data.get("payload") ?? "").trim();
    try {
      const parsed = JSON.parse(payload) as { skills?: Record<string, unknown>[] };
      if (!Array.isArray(parsed.skills)) {
        toast("导入内容需要 {\"skills\": [...]} 结构", "warn");
        return;
      }
      const result = await client.request<{ created: number; updated: number; skipped: number }>(
        "/skills/import",
        { method: "POST", body: { skills: parsed.skills } },
      );
      toast(`导入完成：新增 ${result.created}，更新 ${result.updated}，跳过 ${result.skipped}`, "ok");
      setImportOpen(false);
      await loadList();
    } catch (cause) {
      toast(cause instanceof Error ? cause.message : "导入内容不是合法 JSON", "error");
    }
  }

  const keyword = query.trim().toLowerCase();
  const visible = skills.filter((skill) => {
    const matches = keyword.length === 0
      || `${skill.name} ${skill.description} ${skill.scope} ${skill.agent_name ?? ""} ${skill.department_name ?? ""}`.toLowerCase().includes(keyword);
    return matches && (statusFilter === "all" || skill.status === statusFilter);
  });
  const enabledSkills = skills.filter((skill) => skill.enabled).length;
  const draftSkills = skills.filter((skill) => skill.status === "draft").length;
  const evaluated = candidates.filter((candidate) => candidate.status === "evaluated").length;

  function renderDetail() {
    if (selectedId === null) {
      return <Panel title="技能详情"><EmptyState title="选择一个技能" description="左侧列表里点一条技能，查看内容、版本与操作" /></Panel>;
    }
    if (detailLoading) {
      return <Panel title="技能详情"><div className="panel-body"><LoadingState label="正在读取技能内容" rows={3} /></div></Panel>;
    }
    if (!detail) {
      return <Panel title="技能详情"><EmptyState title="技能不可用" description="它可能已被删除，刷新列表后再试" /></Panel>;
    }
    const skill = detail;
    return (
      <section className="panel">
        <div className="panel-head">
          <h2>{skill.name}</h2>
          <span className="more">v{skill.version} · {skill.source}</span>
        </div>
        <div className="panel-body">
          <div className="admin-meta">
            {skillStatusChip(skill.status)}
            <span className={`chip${skill.enabled ? " ok" : ""}`}>{skill.enabled ? "启用" : "停用"}</span>
            <span className="chip">{scopeLabel(skill)}</span>
            <span className="chip">更新 {fmtTime(skill.updated_at)}</span>
          </div>
          <p className="admin-desc">{skill.description || "无描述"}</p>
          <pre className="admin-content">{skill.content || "（没有内容）"}</pre>
          <div className="admin-row-actions">
            <Button variant="primary" size="sm" type="button"
              onClick={() => {
                setSelectedId(skill.id);
                setEditorId(skill.id);
                setEditorOpen(true);
              }}
            >
              编辑
            </Button>
            <Button size="sm" type="button" onClick={() => toggleSkill(skill.id)}>{skill.enabled ? "停用" : "启用"}</Button>
            <Button size="sm" type="button" onClick={toggleVersions}>版本历史</Button>
            <Button variant="danger" size="sm" type="button" onClick={() => deleteSkill(skill.id)}>删除</Button>
          </div>
          {versionsOpen ? (
            <div className="admin-subpanel">
              <h3>版本历史</h3>
              {versions.length === 0 ? (
                <p className="admin-hint">暂无版本记录。</p>
              ) : (
                <div className="admin-list compact">
                  {versions.map((version) => (
                    <div key={version.id} className="admin-row">
                      <div className="admin-row-main">
                        <div className="task-name">v{version.version} <span className="admin-version">{version.name}</span></div>
                        <div className="task-sub">{version.change_note || "无版本说明"} · {fmtTime(version.created_at)}</div>
                        <div className="admin-meta">
                          {evaluations[version.version] ? (
                            <span className={`chip ${evaluations[version.version].verdict === "passed" ? "ok" : "danger"}`}>
                              {evaluations[version.version].verdict === "passed" ? "验证通过" : "验证未通过"}
                            </span>
                          ) : (
                            <span className="chip">{version.validation_status === "passed" ? "已验证" : "待验证"}</span>
                          )}
                          {version.content_hash ? <span className="chip mono">{version.content_hash.slice(0, 12)}</span> : null}
                          {version.parent_version_id ? <span className="chip">父版本 {version.parent_version_id.slice(0, 8)}</span> : null}
                          {evaluations[version.version] ? (
                            <span className="chip">得分 {evaluations[version.version].score.toFixed(2)}</span>
                          ) : null}
                        </div>
                      </div>
                      <div className="admin-row-actions">
                        <Button size="sm" type="button"
                          disabled={versionBusy === version.version}
                          onClick={() => evaluateVersion(version.version)}
                        >
                          {versionBusy === version.version ? "验证中…" : "复验"}
                        </Button>
                        <Button size="sm" type="button"
                          disabled={busy === "rollback"}
                          onClick={() => rollback(version.version)}
                        >
                          回滚到此版本
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          ) : null}
        </div>
      </section>
    );
  }

  function renderCandidateRow(candidate: SkillCandidate) {
    const working = candidateBusy === candidate.id;
    return (
      <div key={candidate.id} className="admin-block">
        <div className="admin-row">
          <div className="admin-row-main">
            <div className="task-name">
              {candidate.name} <span className="admin-version">得分 {(candidate.score * 100).toFixed(1)}%</span>
            </div>
            <div className="task-sub">{candidate.description || "无描述"}</div>
            <div className="admin-meta">
              {candidateStatusChip(candidate.status)}
              <span className="chip">{SKILL_SCOPE_LABEL[candidate.scope] ?? candidate.scope}</span>
              {candidate.agent_name ? <span className="chip">{candidate.agent_name}</span> : null}
              <span className="chip mono">run {(candidate.run_id ?? "").slice(0, 8) || "—"}</span>
              <span className="chip">置信度 {candidate.confidence?.toFixed(2) ?? "—"}</span>
              {candidate.evaluation.passed === true
                ? <span className="chip ok">校验通过</span>
                : candidate.evaluation.passed === false
                  ? <span className="chip danger">校验未通过</span>
                  : null}
              {typeof candidate.evaluation.step_count === "number"
                ? <span className="chip">{candidate.evaluation.step_count} 步</span>
                : null}
              {candidate.review_reason ? <span className="chip">说明：{candidate.review_reason}</span> : null}
            </div>
          </div>
          <div className="admin-row-actions">
            <Button size="sm" type="button" onClick={() => toggleSources(candidate.id)}>
              {sourceOpenId === candidate.id ? "收起来源" : "来源"}
            </Button>
            {candidate.status === "pending" ? (
              <Button size="sm" type="button" disabled={working} onClick={() => evaluateCandidate(candidate.id)}>评测</Button>
            ) : null}
            {candidate.status === "evaluated" ? (
              <>
                <Button variant="primary" size="sm" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "publish")}>发布为技能</Button>
                <Button size="sm" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "request_changes")}>要求修改</Button>
                <Button variant="danger" size="sm" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "rejected")}>拒绝</Button>
              </>
            ) : null}
            {candidate.status === "pending" ? (
              <>
                <Button size="sm" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "request_changes")}>要求修改</Button>
                <Button variant="danger" size="sm" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "rejected")}>拒绝</Button>
              </>
            ) : null}
          </div>
        </div>
        {sourceOpenId === candidate.id ? (
          <div className="admin-approval-body">
            {(sources[candidate.id] ?? []).length === 0 ? (
              <p className="admin-hint">还没有来源记录。</p>
            ) : (
              <div className="admin-list compact">
                {(sources[candidate.id] ?? []).map((source) => (
                  <div className="admin-row" key={source.id}>
                    <div className="admin-row-main">
                      <div className="task-name">{source.source_type} · {source.source_id.slice(0, 8)}</div>
                      <div className="task-sub">{source.contribution || source.evidence_ref || "无补充说明"}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : null}
        {candidate.status === "evaluated" ? (
          <div className="admin-approval-body">
            <label className="admin-reason-wrap">审核说明（可选，会写入候选记录）
              <textarea
                className="admin-reason"
                rows={2}
                maxLength={500}
                placeholder="为什么发布或拒绝"
                ref={(element) => {
                  reasonRefs.current[candidate.id] = element;
                }}
              />
            </label>
          </div>
        ) : null}
      </div>
    );
  }

  return (
    <section className="view active" data-panel="skills">
      <PageHead
        title="Skills"
        description="维护企业技能的内容、启停与版本，并在发布前预览命中情况。"
        meta={<span className="admin-scope"><i />租户级</span>}
        actions={(
          <>
            <Button variant="ghost" type="button" onClick={() => goBack("more")}>← 返回</Button>
            <Button type="button" onClick={() => void loadList()}>刷新</Button>
            <Button type="button" onClick={() => void exportSkills()}>导出</Button>
            <Button type="button" onClick={() => setImportOpen((open) => !open)}>导入</Button>
            <Button type="button"
              disabled={packageBusy}
              title="选择包含 SKILL.md 的目录，先预览再导入"
              onClick={() => packageInputRef.current?.click()}
            >
              {packageBusy ? "导入中…" : "导入本地技能包"}
            </Button>
            <input
              ref={(element) => {
                packageInputRef.current = element;
                element?.setAttribute("webkitdirectory", "");
              }}
              type="file"
              multiple
              hidden
              onChange={(event) => {
                const files = event.target.files;
                if (files) void importPackage(files);
                event.target.value = "";
              }}
            />
            <Button type="button" onClick={() => setPreviewOpen((open) => !open)}>匹配预览</Button>
            <Button type="button" onClick={toggleCandidates}>学习候选</Button>
            <Button type="button" onClick={toggleEffectiveness}>
              {effectivenessOpen ? "收起效果观察" : "效果观察"}
            </Button>
            <Button variant="primary" type="button"
              onClick={() => {
                setEditorId(null);
                setEditorOpen(true);
              }}
            >
              ＋ 新建技能
            </Button>
          </>
        )}
      />

      <ContextWorkspaceNav active="skills" />

      {error ? <ErrorState title="Skills 读取失败" message={error} retry={() => void loadList()} /> : null}

      {!masterEnabled ? (
        <Insight text="技能运行时总开关已关闭，所有技能都不会参与匹配；确认后再重新开启。" tone="warn" />
      ) : evaluated > 0 ? (
        <Insight text={`${enabledSkills} 个技能参与匹配，另有 ${evaluated} 个学习候选已评测，等待发布或拒绝。`} tone="warn" />
      ) : (
        <Insight text={`${enabledSkills} 个技能参与匹配，${draftSkills} 个草稿尚未发布；保存内容有变化才会升版。`} tone="ok" />
      )}

      <StatsRow cells={[
        { label: "技能总数", value: skills.length },
        { label: "已发布", value: skills.filter((skill) => skill.status === "published").length },
        { label: "启用", value: skills.filter((skill) => skill.enabled).length },
        { label: "运行时总开关", value: masterEnabled ? "开启" : "关闭", tone: masterEnabled ? "ok" : "danger" },
      ]} />

      {importOpen ? (
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>导入技能</h2>
            <button className="more" type="button" onClick={() => setImportOpen(false)}>收起</button>
          </div>
          <form className="admin-form" onSubmit={(event) => void importSkills(event)}>
            <Textarea
              label={'粘贴导出的 JSON（数组或 { "skills": [...] }）'}
              fieldClassName="span-2"
              name="payload"
              required
              rows={10}
              placeholder={'{"skills":[{"name":"...","content":"..."}]}'}
            />
            <div className="admin-form-actions">
              <Button type="button" onClick={() => setImportOpen(false)}>取消</Button>
              <Button variant="primary" type="submit">导入并合并</Button>
            </div>
            <p className="admin-hint">同名技能会按内容更新或跳过；导入结果会返回新增、更新与跳过的数量。</p>
          </form>
        </section>
      ) : null}

      {editorOpen ? (() => {
        const skill = editorId ? detail : null;
        return (
          <section className="panel admin-form-panel">
            <div className="panel-head">
              <h2>{editorId ? "编辑技能" : "新建技能"}</h2>
              <button className="more" type="button" onClick={closeEditor}>收起</button>
            </div>
            <form
              key={`${editorId ?? "new"}-${skill?.version ?? 0}`}
              className="admin-form"
              onSubmit={(event) => void saveSkill(event)}
            >
              <input type="hidden" name="skill_id" value={editorId ?? ""} />
              <Input label="名称" name="name" required pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{1,119}" defaultValue={skill?.name ?? ""} placeholder="refund-playbook" />
              <Input label="版本说明" name="change_note" maxLength={500} placeholder="这次改动改了什么（可选）" />
              <Input label="描述" fieldClassName="span-2" name="description" maxLength={500} defaultValue={skill?.description ?? ""} placeholder="给 Agent 看的一句话说明" />
              <Select label="范围" name="scope" defaultValue={skill?.scope ?? "enterprise"}>
                {SKILL_SCOPES.map((scope) => (
                  <option key={scope} value={scope}>{SKILL_SCOPE_LABEL[scope]}</option>
                ))}
              </Select>
              <Select label="状态" name="status" defaultValue={skill?.status ?? "published"}>
                {(["draft", "published", "archived"] as SkillStatus[]).map((status) => (
                  <option key={status} value={status}>
                    {status === "draft" ? "草稿" : status === "archived" ? "已归档" : "已发布"}
                  </option>
                ))}
              </Select>
              <Select label="归属 Agent（范围为 Agent 时必填）" name="agent_id" defaultValue={skill?.agent_id ?? ""}>
                <option value="">按范围自动</option>
                {agents.map((agent) => (
                  <option key={agent.id} value={agent.id}>{agent.name}</option>
                ))}
              </Select>
              <Select label="归属部门（范围为部门时必填）" name="department_id" defaultValue={skill?.department_id ?? ""}>
                <option value="">按范围自动</option>
                {departments.map((department) => (
                  <option key={department.id} value={department.id}>{department.name}</option>
                ))}
              </Select>
              <Select label="归属项目（范围为项目时必填）" name="project_id" defaultValue={skill?.project_id ?? ""}>
                <option value="">按范围自动</option>
                {projects.map((project) => (
                  <option key={project.id} value={project.id}>{project.name}</option>
                ))}
              </Select>
              <label className="admin-check span-2">
                <input type="checkbox" name="enabled" defaultChecked={skill?.enabled !== false} /> 启用（关闭后运行时不注入）
              </label>
              <Textarea
                label="技能内容"
                fieldClassName="span-2"
                name="content"
                required
                rows={10}
                placeholder="触发条件、步骤、约束与示例。保存后版本号 +1。"
                defaultValue={skill?.content ?? ""}
              />
              <div className="admin-form-actions">
                <Button type="button" onClick={closeEditor}>取消</Button>
                <Button variant="primary" type="submit" disabled={busy === "save"}>保存技能</Button>
              </div>
              <p className="admin-hint">同名技能在租户内唯一；内容变化会生成新版本，无变化不升版。</p>
            </form>
          </section>
        );
      })() : null}

      {previewOpen ? (
        <section className="panel admin-form-panel">
          <div className="panel-head">
            <h2>匹配预览</h2>
            <button className="more" type="button" onClick={() => setPreviewOpen(false)}>收起</button>
          </div>
          <div className="panel-body">
            <div className="admin-toolbar">
              <input
                id="skill-preview-query"
                className="admin-search"
                defaultValue={previewQuery}
                ref={previewInputRef}
                placeholder="输入一个真实问题，看看会命中哪些技能"
              />
              <Button variant="primary" size="sm" type="button" disabled={busy === "preview"} onClick={() => void runPreview()}>预览</Button>
            </div>
            {preview === null ? (
              <p className="admin-hint">预览只读，不会改动技能或运行记录；总开关关闭时不会命中任何技能。</p>
            ) : !preview.master_enabled ? (
              <div className="io-block danger">技能总开关已关闭，运行时不注入任何技能。</div>
            ) : preview.matches.length === 0 ? (
              <EmptyState title="没有匹配的技能" description="换一个问题，或先发布相关技能" />
            ) : (
              <ol className="admin-matches">
                {preview.matches.map((match) => (
                  <li key={match.id}>
                    <strong>{match.name}</strong>
                    <span className="chip">v{match.version}</span>
                    <span className="chip">{SKILL_SCOPE_LABEL[match.scope] ?? match.scope}</span>
                    <span className="admin-score">{(match.score * 100).toFixed(1)}%</span>
                    <p>{match.description || "无描述"}</p>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </section>
      ) : null}

      <div className="admin-split">
        <Panel title="技能目录" actions={`显示 ${visible.length} / ${skills.length}`}>
          <div className="admin-toolbar">
            <input id="skill-search" className="admin-search" defaultValue={query} ref={searchRef} placeholder="搜索名称、描述或归属" />
            <Button size="sm" type="button" onClick={() => setQuery(searchRef.current?.value ?? "")}>搜索</Button>
          </div>
          <Tabs
            items={FILTERS}
            active={statusFilter}
            onSelect={(id) => setStatusFilter(id as SkillFilter)}
            ariaLabel="技能筛选"
          />
          {visible.length === 0 ? (
            <EmptyState
              title={skills.length === 0 ? "还没有技能" : "没有匹配的技能"}
              description={skills.length === 0 ? "新建一个技能，把流程与约束写成可复用的说明" : "换个关键词或状态筛选"}
            />
          ) : (
            <div className="admin-list">
              {visible.map((skill) => (
                <button
                  key={skill.id}
                  className={`admin-row selectable${skill.id === selectedId ? " active" : ""}`}
                  type="button"
                  onClick={() => {
                    setSelectedId(skill.id);
                    setVersions([]);
                    setVersionsOpen(false);
                  }}
                >
                  <div className="admin-row-main">
                    <div className="task-name">{skill.name} <span className="admin-version">v{skill.version}</span></div>
                    <div className="task-sub">{skill.description || "无描述"}</div>
                    <div className="admin-meta">
                      {skillStatusChip(skill.status)}
                      <span className={`chip${skill.enabled ? " ok" : ""}`}>{skill.enabled ? "启用" : "停用"}</span>
                      <span className="chip">{scopeLabel(skill)}</span>
                    </div>
                  </div>
                  <div className="admin-row-actions"><span className="admin-link">查看 →</span></div>
                </button>
              ))}
            </div>
          )}
        </Panel>
        {renderDetail()}
      </div>

      {effectivenessOpen ? (
        <section className="panel">
          <div className="panel-head">
            <h2>技能效果观察</h2>
            <div className="admin-row-actions">
              {[7, 30, 90].map((days) => (
                <Button
                  key={days}
                  size="sm"
                  variant={effectivenessDays === days ? "primary" : undefined}
                  type="button"
                  onClick={() => {
                    setEffectivenessDays(days);
                    void loadEffectiveness(days, effectivenessSkill);
                  }}
                >
                  {days} 天
                </Button>
              ))}
              <Button size="sm" type="button" onClick={() => void loadEffectiveness()}>刷新</Button>
            </div>
          </div>
          <div className="panel-body">
            {effectiveness === null ? (
              <LoadingState label={effectivenessBusy ? "正在读取观察指标" : "点击刷新加载观察指标"} rows={2} />
            ) : (
              <>
                <Insight text={effectiveness.attribution.notes.join(" ")} tone="warn" />
                <StatsRow cells={[
                  { label: "基线 Run", value: effectiveness.baseline.runs },
                  { label: "基线完成率", value: formatRate(effectiveness.baseline.completed_rate) },
                  { label: "曝光技能", value: effectiveness.skills.length },
                  { label: "无快照 Run", value: effectiveness.uncounted.runs_without_snapshot, tone: effectiveness.uncounted.runs_without_snapshot ? "danger" : undefined },
                ]} />
                <p className="admin-hint">
                  只观察技能曝光后的结果，不作因果归因；样本少于 {effectiveness.attribution.min_sample} 个终态 Run 时不展示比率。
                </p>
                {effectiveness.skills.length === 0 ? (
                  <EmptyState title="没有技能曝光记录" description="当前时间窗内没有可观察的运行" />
                ) : (
                  <div className="admin-list">
                    {effectiveness.skills.map((entry) => (
                      <button
                        key={`${entry.skill_id}:${entry.version}`}
                        className={`admin-row selectable${effectivenessSkill === entry.skill_id ? " active" : ""}`}
                        type="button"
                        onClick={() => {
                          setEffectivenessSkill(entry.skill_id);
                          void loadEffectiveness(effectivenessDays, entry.skill_id);
                        }}
                      >
                        <div className="admin-row-main">
                          <div className="task-name">
                            {entry.name} <span className="admin-version">v{entry.version}</span>
                          </div>
                          <div className="task-sub">
                            曝光 {entry.exposures} · 终态 {entry.terminal_runs} · 完成率 {formatRate(entry.completed_rate)}
                            {" · "}Token {formatNumber(entry.avg_tokens)} · 耗时中位 {formatNumber(entry.duration_ms_p50, "ms")}
                            {" · "}工具错误率 {formatRate(entry.tool_error_rate)}
                          </div>
                          <div className="admin-meta">
                            <span className={`chip${entry.sufficient_sample ? "" : " warn"}`}>
                              {entry.sufficient_sample ? "样本充足" : "样本不足"}
                            </span>
                            <span className="chip">
                              较基线 {entry.deltas_vs_baseline.completed_rate === null
                                ? "不可比"
                                : `${(entry.deltas_vs_baseline.completed_rate * 100).toFixed(1)}pp`}
                            </span>
                            <span className="chip mono">{entry.content_digest.slice(0, 12) || "无摘要"}</span>
                          </div>
                        </div>
                        <div className="admin-row-actions"><span className="admin-link">样本 Run →</span></div>
                      </button>
                    ))}
                  </div>
                )}
                {effectivenessSkill ? (
                  <div className="admin-subpanel">
                    <h3>Run 追溯 · {effectivenessSkill.slice(0, 8)}</h3>
                    {effectivenessRuns.length === 0 ? (
                      <p className="admin-hint">没有可追溯的 Run。</p>
                    ) : (
                      <div className="admin-list compact">
                        {effectivenessRuns.map((run) => (
                          <div className="admin-row" key={run.run_id}>
                            <div className="admin-row-main">
                              <div className="task-name">run {run.run_id.slice(0, 8)} · {run.status}</div>
                              <div className="task-sub">
                                {run.terminal ? "终态" : "非终态"} · Token {formatNumber(run.tokens)}
                                {" · "}工具错误 {formatNumber(run.tool_errors)} · 曝光
                                {" "}{run.skills.map((skill) => `${skill.name} v${skill.version}`).join("、") || "无"}
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                ) : null}
              </>
            )}
          </div>
        </section>
      ) : null}

      {candidatesOpen ? (
        <section className="panel admin-candidates">
          <div className="panel-head">
            <h2>学习候选</h2>
            <span className="more">从已完成的运行提炼，评测通过后才会发布为技能</span>
          </div>
          <div className="panel-body">
            <div className="admin-toolbar admin-toolbar-flat">
              <input
                id="candidate-run-id"
                className="admin-search"
                placeholder="粘贴一次已完成运行的 ID 生成候选"
                value={candidateRunId}
                onChange={(event) => setCandidateRunId(event.target.value)}
              />
              <Button size="sm" type="button" disabled={candidateBusy === "new"} onClick={generateCandidate}>
                {candidateBusy === "new" ? "生成中…" : "生成候选"}
              </Button>
              <Button size="sm" type="button" disabled={extracting} onClick={extractCandidates}>
                {extracting ? "提取中…" : "从交付事件提取"}
              </Button>
              <Button size="sm" type="button" onClick={() => void loadCandidates()}>刷新</Button>
            </div>
            <p className="admin-hint">
              提取只读真实交付事件：同项目至少两条完整 apply→commit→ci→merge 链路才会达到可发布置信度。
            </p>
            {candidatesLoading ? (
              <LoadingState label="正在读取学习候选" rows={2} />
            ) : candidates.length === 0 ? (
              <EmptyState title="还没有学习候选" description="运行的步骤足够完整时，可以把它提炼成技能候选" />
            ) : (
              <div className="admin-list">
                {candidates.map((candidate) => renderCandidateRow(candidate))}
              </div>
            )}
          </div>
        </section>
      ) : null}
    </section>
  );
}
