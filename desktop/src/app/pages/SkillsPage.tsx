import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";

import type {
  AgentSummary,
  Department,
  SkillCandidate,
  SkillDefinition,
  SkillPreview,
  SkillStatus,
  SkillVersion,
} from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { goBack } from "../router";

type SkillFilter = "all" | SkillStatus;

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

const SKILL_SCOPES = ["enterprise", "department", "agent", "personal", "public"] as const;
const SKILL_SCOPE_LABEL: Record<string, string> = {
  enterprise: "企业",
  department: "部门",
  agent: "Agent",
  personal: "个人",
  public: "公开",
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
};

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function scopeLabel(skill: SkillDefinition): string {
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

function Panel({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  return (
    <section className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {more ? <span className="more">{more}</span> : null}
      </div>
      {children}
    </section>
  );
}

function EmptyState({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="empty">
      <div className="empty-mark">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7">
          <path d="M4 6h16M4 12h16M4 18h10" />
        </svg>
      </div>
      <strong>{title}</strong>
      <p>{hint}</p>
    </div>
  );
}

function Insight({ text, tone = "info" }: { text: string; tone?: "info" | "warn" | "ok" }) {
  const label = tone === "warn" ? "需要关注" : tone === "ok" ? "运行良好" : "智能提示";
  return (
    <div className={`admin-insight${tone === "info" ? "" : ` is-${tone}`}`}>
      <span className="admin-insight-glyph">{SPARK}</span>
      <div className="admin-insight-copy"><strong>{label}</strong><span>{text}</span></div>
    </div>
  );
}

function Stats({ cells }: { cells: { label: string; value: string | number; tone?: "danger" | "ok" }[] }) {
  const hasValue = cells.some((cell) => {
    const numeric = typeof cell.value === "number" ? cell.value : Number.parseFloat(String(cell.value));
    return !Number.isFinite(numeric) || numeric !== 0;
  });
  if (!hasValue) return null;
  return (
    <div className="stat-row admin-stats">
      {cells.map((cell) => (
        <div key={cell.label} className={`stat-cell${cell.tone ? ` is-${cell.tone}` : ""}`}>
          <span>{cell.label}</span>
          <strong style={cell.tone ? { color: `var(--${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

function AdminHead({
  title,
  description,
  onMore,
  actions,
}: {
  title: string;
  description: string;
  onMore: () => void;
  actions: ReactNode;
}) {
  return (
    <div className="page-head admin-head">
      <div className="admin-head-main">
        <div className="admin-eyebrow">
          <span className="admin-eyebrow-glyph">{SPARK}</span>
          扩展中心 · 智能管理
        </div>
        <div className="admin-title-line">
          <h1>{title}</h1>
          <span className="admin-scope"><i></i>租户级</span>
        </div>
        <p>{description}</p>
      </div>
      <div className="actions admin-actions">
        <button className="btn ghost" type="button" onClick={onMore}>← 返回</button>
        {actions}
      </div>
    </div>
  );
}

function Tabs({ active, onSelect }: { active: SkillFilter; onSelect: (id: SkillFilter) => void }) {
  return (
    <div className="tabs admin-tabs">
      {FILTERS.map((tab) => (
        <button
          key={tab.id}
          className={`tab${tab.id === active ? " active" : ""}`}
          type="button"
          onClick={() => onSelect(tab.id)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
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
  const [importOpen, setImportOpen] = useState(false);
  const [packageBusy, setPackageBusy] = useState(false);

  const searchRef = useRef<HTMLInputElement | null>(null);
  const previewInputRef = useRef<HTMLInputElement | null>(null);
  const packageInputRef = useRef<HTMLInputElement | null>(null);
  const reasonRefs = useRef<Record<string, HTMLTextAreaElement | null>>({});

  const loadList = useCallback(async (alive: () => boolean = () => true) => {
    try {
      const [list, agentList, departmentList] = await Promise.all([
        client.request<{ scope: string; master_enabled: boolean; skills: SkillDefinition[] }>("/skills"),
        client.request<AgentSummary[]>("/agents"),
        client.request<Department[]>("/departments"),
      ]);
      if (!alive()) return;
      setSkills(list.skills ?? []);
      setMasterEnabled(Boolean(list.master_enabled));
      setAgents(agentList);
      setDepartments(departmentList);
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

  async function decideCandidate(candidateId: string, decision: "approved" | "rejected") {
    if (candidateBusy) return;
    setCandidateBusy(candidateId);
    try {
      const reason = reasonRefs.current[candidateId]?.value ?? "";
      await client.request(`/learning/candidates/${encodeURIComponent(candidateId)}/decision`, {
        method: "POST",
        body: { decision, reason, scope: "agent" },
      });
      toast(decision === "approved" ? "候选技能已采纳" : "候选技能已拒绝", "ok");
      await loadCandidates();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setCandidateBusy(null);
    }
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
      return <Panel title="技能详情"><EmptyState title="选择一个技能" hint="左侧列表里点一条技能，查看内容、版本与操作" /></Panel>;
    }
    if (detailLoading) {
      return <Panel title="技能详情"><div className="panel-body muted-box">正在读取技能内容……</div></Panel>;
    }
    if (!detail) {
      return <Panel title="技能详情"><EmptyState title="技能不可用" hint="它可能已被删除，刷新列表后再试" /></Panel>;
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
            <button
              className="btn sm primary"
              type="button"
              onClick={() => {
                setSelectedId(skill.id);
                setEditorId(skill.id);
                setEditorOpen(true);
              }}
            >
              编辑
            </button>
            <button className="btn sm" type="button" onClick={() => toggleSkill(skill.id)}>{skill.enabled ? "停用" : "启用"}</button>
            <button className="btn sm" type="button" onClick={toggleVersions}>版本历史</button>
            <button className="btn sm danger" type="button" onClick={() => deleteSkill(skill.id)}>删除</button>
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
                      </div>
                      <div className="admin-row-actions">
                        <button
                          className="btn sm"
                          type="button"
                          disabled={busy === "rollback"}
                          onClick={() => rollback(version.version)}
                        >
                          回滚到此版本
                        </button>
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
              <span className="chip mono">run {candidate.run_id.slice(0, 8)}</span>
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
            {candidate.status === "pending" ? (
              <button className="btn sm" type="button" disabled={working} onClick={() => evaluateCandidate(candidate.id)}>评测</button>
            ) : null}
            {candidate.status === "evaluated" ? (
              <>
                <button className="btn sm primary" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "approved")}>发布为技能</button>
                <button className="btn sm danger" type="button" disabled={working} onClick={() => void decideCandidate(candidate.id, "rejected")}>拒绝</button>
              </>
            ) : null}
          </div>
        </div>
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
      <AdminHead
        title="Skills"
        description="维护企业技能的内容、启停与版本，并在发布前预览命中情况。"
        onMore={() => goBack("more")}
        actions={(
          <>
            <button className="btn" type="button" onClick={() => void loadList()}>刷新</button>
            <button className="btn" type="button" onClick={() => void exportSkills()}>导出</button>
            <button className="btn" type="button" onClick={() => setImportOpen((open) => !open)}>导入</button>
            <button
              className="btn"
              type="button"
              disabled={packageBusy}
              title="选择包含 SKILL.md 的目录，先预览再导入"
              onClick={() => packageInputRef.current?.click()}
            >
              {packageBusy ? "导入中…" : "导入本地技能包"}
            </button>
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
            <button className="btn" type="button" onClick={() => setPreviewOpen((open) => !open)}>匹配预览</button>
            <button className="btn" type="button" onClick={toggleCandidates}>学习候选</button>
            <button
              className="btn primary"
              type="button"
              onClick={() => {
                setEditorId(null);
                setEditorOpen(true);
              }}
            >
              ＋ 新建技能
            </button>
          </>
        )}
      />

      {error ? <div className="io-block danger admin-error">{error}</div> : null}

      {!masterEnabled ? (
        <Insight text="技能运行时总开关已关闭，所有技能都不会参与匹配；确认后再重新开启。" tone="warn" />
      ) : evaluated > 0 ? (
        <Insight text={`${enabledSkills} 个技能参与匹配，另有 ${evaluated} 个学习候选已评测，等待发布或拒绝。`} tone="warn" />
      ) : (
        <Insight text={`${enabledSkills} 个技能参与匹配，${draftSkills} 个草稿尚未发布；保存内容有变化才会升版。`} tone="ok" />
      )}

      <Stats cells={[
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
            <label className="span-2">粘贴导出的 JSON（数组或 {'{ "skills": [...] }'}）
              <textarea name="payload" required rows={10} placeholder={'{"skills":[{"name":"...","content":"..."}]}'} />
            </label>
            <div className="admin-form-actions">
              <button className="btn" type="button" onClick={() => setImportOpen(false)}>取消</button>
              <button className="btn primary" type="submit">导入并合并</button>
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
              <label>名称
                <input name="name" required pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{1,119}" defaultValue={skill?.name ?? ""} placeholder="refund-playbook" />
              </label>
              <label>版本说明<input name="change_note" maxLength={500} placeholder="这次改动改了什么（可选）" /></label>
              <label className="span-2">描述
                <input name="description" maxLength={500} defaultValue={skill?.description ?? ""} placeholder="给 Agent 看的一句话说明" />
              </label>
              <label>范围
                <select name="scope" defaultValue={skill?.scope ?? "enterprise"}>
                  {SKILL_SCOPES.map((scope) => (
                    <option key={scope} value={scope}>{SKILL_SCOPE_LABEL[scope]}</option>
                  ))}
                </select>
              </label>
              <label>状态
                <select name="status" defaultValue={skill?.status ?? "published"}>
                  {(["draft", "published", "archived"] as SkillStatus[]).map((status) => (
                    <option key={status} value={status}>
                      {status === "draft" ? "草稿" : status === "archived" ? "已归档" : "已发布"}
                    </option>
                  ))}
                </select>
              </label>
              <label>归属 Agent（范围为 Agent 时必填）
                <select name="agent_id" defaultValue={skill?.agent_id ?? ""}>
                  <option value="">按范围自动</option>
                  {agents.map((agent) => (
                    <option key={agent.id} value={agent.id}>{agent.name}</option>
                  ))}
                </select>
              </label>
              <label>归属部门（范围为部门时必填）
                <select name="department_id" defaultValue={skill?.department_id ?? ""}>
                  <option value="">按范围自动</option>
                  {departments.map((department) => (
                    <option key={department.id} value={department.id}>{department.name}</option>
                  ))}
                </select>
              </label>
              <label className="admin-check span-2">
                <input type="checkbox" name="enabled" defaultChecked={skill?.enabled !== false} /> 启用（关闭后运行时不注入）
              </label>
              <label className="span-2">技能内容
                <textarea name="content" required rows={10} placeholder="触发条件、步骤、约束与示例。保存后版本号 +1。" defaultValue={skill?.content ?? ""} />
              </label>
              <div className="admin-form-actions">
                <button className="btn" type="button" onClick={closeEditor}>取消</button>
                <button className="btn primary" type="submit" disabled={busy === "save"}>保存技能</button>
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
              <button className="btn sm primary" type="button" disabled={busy === "preview"} onClick={() => void runPreview()}>预览</button>
            </div>
            {preview === null ? (
              <p className="admin-hint">预览只读，不会改动技能或运行记录；总开关关闭时不会命中任何技能。</p>
            ) : !preview.master_enabled ? (
              <div className="io-block danger">技能总开关已关闭，运行时不注入任何技能。</div>
            ) : preview.matches.length === 0 ? (
              <EmptyState title="没有匹配的技能" hint="换一个问题，或先发布相关技能" />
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
        <Panel title="技能目录" more={`显示 ${visible.length} / ${skills.length}`}>
          <div className="admin-toolbar">
            <input id="skill-search" className="admin-search" defaultValue={query} ref={searchRef} placeholder="搜索名称、描述或归属" />
            <button className="btn sm" type="button" onClick={() => setQuery(searchRef.current?.value ?? "")}>搜索</button>
          </div>
          <Tabs active={statusFilter} onSelect={setStatusFilter} />
          {visible.length === 0 ? (
            <EmptyState
              title={skills.length === 0 ? "还没有技能" : "没有匹配的技能"}
              hint={skills.length === 0 ? "新建一个技能，把流程与约束写成可复用的说明" : "换个关键词或状态筛选"}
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

      {candidatesOpen ? (
        <section className="panel admin-candidates">
          <div className="panel-head">
            <h2>学习候选</h2>
            <span className="more">从已完成的运行提炼，评测通过后才会发布为技能</span>
          </div>
          <div className="panel-body">
            <div className="admin-toolbar admin-toolbar-flat">
              <input id="candidate-run-id" className="admin-search" placeholder="粘贴一次已完成运行的 ID 生成候选" />
              <button className="btn sm" type="button">生成候选</button>
              <button className="btn sm" type="button" onClick={() => void loadCandidates()}>刷新</button>
            </div>
            {candidatesLoading ? (
              <div className="muted-box">正在读取学习候选……</div>
            ) : candidates.length === 0 ? (
              <EmptyState title="还没有学习候选" hint="运行的步骤足够完整时，可以把它提炼成技能候选" />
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
