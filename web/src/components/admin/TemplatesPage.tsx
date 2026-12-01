import { useEffect, useMemo, useState, type FormEvent } from "react";

import { api } from "../../api";
import type { TemplateItem } from "../../types";
import { ContentPanel, DataRow, EmptyHint, PageHeader, PrimaryButton, SearchField } from "../content";
import type { Notify } from "../Toast";

const KIND_LABELS: Record<string, string> = {
  knowledge: "知识文档",
  meeting: "会议记录",
  project: "项目结构",
  agent: "Agent 配置",
  workflow: "工作流",
  evaluation: "评测任务",
  decision: "架构决策",
  execution: "执行报告",
};

export function TemplatesPage({ notify }: { notify: Notify }) {
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  const load = useMemo(() => async () => {
    try {
      setTemplates(await api.templates());
    } catch (error) {
      notify(error instanceof Error ? error.message : "模板加载失败");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void load();
  }, [load]);

  async function remove(template: TemplateItem) {
    if (!window.confirm(`删除模板「${template.name}」？`)) return;
    try {
      await api.deleteTemplate(template.id);
      notify("模板已删除");
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    let definition: Record<string, unknown> = {};
    const raw = String(data.get("definition") || "").trim();
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
          throw new Error("必须是 JSON 对象");
        }
        definition = parsed as Record<string, unknown>;
      } catch (error) {
        notify(error instanceof Error ? error.message : "定义不是合法 JSON");
        return;
      }
    }
    setSaving(true);
    try {
      await api.createTemplate({
        name: String(data.get("name") || ""),
        kind: String(data.get("kind") || "knowledge"),
        description: String(data.get("description") || ""),
        definition,
      });
      notify("模板已创建");
      setFormOpen(false);
      await load();
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建失败");
    } finally {
      setSaving(false);
    }
  }

  const visible = templates.filter((template) =>
    `${template.name} ${template.kind} ${KIND_LABELS[template.kind] ?? ""}`.toLowerCase().includes(query.toLowerCase()),
  );

  return (
    <div className="cx-page">
      <PageHeader
        title="模板管理"
        subtitle="定义知识文档、Agent、工作流等资源的元数据结构，创建时一键套用。"
        actions={<PrimaryButton onClick={() => setFormOpen((open) => !open)}>新建模板</PrimaryButton>}
      />
      <ContentPanel title="模板目录" detail={`共 ${templates.length} 个模板`}>
        <SearchField value={query} onChange={setQuery} placeholder="搜索模板名称或类型" />
        {loading ? (
          <EmptyHint>加载中…</EmptyHint>
        ) : visible.length === 0 ? (
          <EmptyHint>暂无模板，点击右上角「新建模板」创建第一个。</EmptyHint>
        ) : (
          <ul className="cx-admin-list">
            {visible.map((template) => (
              <li key={template.id}>
                <DataRow
                  name={template.name}
                  detail={`${KIND_LABELS[template.kind] ?? template.kind}${template.description ? ` · ${template.description}` : ""}`}
                  state={template.kind}
                  action="删除"
                  onAction={() => void remove(template)}
                />
              </li>
            ))}
          </ul>
        )}
      </ContentPanel>

      {formOpen && (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={(event) => void create(event)}>
            <h3>新建模板</h3>
            <label>名称<input name="name" required maxLength={200} /></label>
            <label>类型<select name="kind">{Object.entries(KIND_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
            <label>描述<input name="description" maxLength={1000} /></label>
            <label>定义（JSON，可选）<textarea name="definition" rows={5} placeholder='如 {"category":"","tags":[],"source":{"type":""}}' /></label>
            <div className="cx-dialog-actions">
              <button type="button" className="cx-link" onClick={() => setFormOpen(false)}>取消</button>
              <PrimaryButton type="submit" disabled={saving}>{saving ? "创建中…" : "创建"}</PrimaryButton>
            </div>
          </form>
        </dialog>
      )}
    </div>
  );
}
