import { useCallback, useEffect, useState, type FormEvent } from "react";

import { api } from "../../api";
import { formatDateTime, shortId } from "../../lib/format";
import type { ConnectorKind, DataSource, DataSourceRun, KnowledgeBase } from "../../types";
import {
  ContentPanel,
  DataRow,
  EmptyHint,
  FactList,
  PageHeader,
  PrimaryButton,
  SearchField,
  StatePill,
  StepCard,
} from "../content";
import type { Tone } from "../content";
import { Icon } from "../Icon";
import type { Notify } from "../Toast";

const CONNECTOR_LABELS: Record<ConnectorKind, string> = {
  filesystem: "文件系统 / NAS",
  s3: "S3 / RustFS / MinIO",
  webdav: "WebDAV",
  postgres: "PostgreSQL 查询",
  github: "GitHub 仓库",
  feishu_wiki: "飞书知识库",
};

const CONNECTOR_TEMPLATES: Record<ConnectorKind, Record<string, unknown>> = {
  filesystem: { root: "/app/data/demo-docs" },
  s3: { bucket: "ipx-documents", prefix: "" },
  webdav: { url: "https://dav.example.com/", username_env: "WEBDAV_USERNAME", password_env: "WEBDAV_PASSWORD" },
  postgres: {
    dsn_env: "SOURCE_DATABASE_URL",
    query: "SELECT id, title, content, updated_at FROM articles",
    id_column: "id",
    title_column: "title",
    content_column: "content",
    updated_at_column: "updated_at",
  },
  github: { owner: "your-org", repo: "your-repo", path: "", token_env: "GITHUB_TOKEN" },
  feishu_wiki: { space_id: "your-space-id" },
};

function runTone(status: string): Tone {
  if (status === "success" || status === "completed") return "ok";
  if (status === "failed" || status === "error") return "bad";
  if (status === "running" || status === "queued") return "warn";
  return "neutral";
}

function runLabel(status: string): string {
  if (status === "success" || status === "completed") return "成功";
  if (status === "failed" || status === "error") return "失败";
  if (status === "running") return "运行中";
  if (status === "queued") return "排队中";
  return status;
}

export function DataSourcesPage({ notify }: { notify: Notify }) {
  const [sources, setSources] = useState<DataSource[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<KnowledgeBase[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [runs, setRuns] = useState<DataSourceRun[]>([]);
  const [query, setQuery] = useState("");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [connectorKind, setConnectorKind] = useState<ConnectorKind>("filesystem");
  const [connectorConfig, setConnectorConfig] = useState(() => JSON.stringify(CONNECTOR_TEMPLATES.filesystem, null, 2));
  const [busy, setBusy] = useState(false);

  const loadSources = useCallback(async () => {
    const list = await api.dataSources();
    setSources(list);
    return list;
  }, []);

  const loadRuns = useCallback(async (sourceId: string) => {
    setRuns(await api.dataSourceRuns(sourceId, 20));
  }, []);

  useEffect(() => {
    void Promise.all([loadSources(), api.knowledgeBases().then(setKnowledgeBases)]).catch((error: unknown) =>
      notify(error instanceof Error ? error.message : "加载数据源失败"),
    );
  }, [loadSources, notify]);

  useEffect(() => {
    if (selectedId || sources.length === 0) return;
    const first = sources[0];
    setSelectedId(first.id);
    void loadRuns(first.id).catch(() => setRuns([]));
  }, [loadRuns, selectedId, sources]);

  const selected = sources.find((source) => source.id === selectedId) ?? null;
  const latestRun = runs[0] ?? null;
  const visible = sources.filter((source) => {
    const keyword = query.trim().toLocaleLowerCase();
    return keyword.length === 0 || `${source.name} ${source.kind}`.toLocaleLowerCase().includes(keyword);
  });

  function knowledgeBaseName(id: string): string {
    return knowledgeBases.find((kb) => kb.id === id)?.name ?? shortId(id);
  }

  function readConnectorConfig(): Record<string, unknown> {
    let parsed: unknown;
    try {
      parsed = JSON.parse(connectorConfig);
    } catch {
      throw new Error("连接器配置不是合法 JSON");
    }
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("连接器配置必须是 JSON 对象");
    }
    return parsed as Record<string, unknown>;
  }

  function changeConnectorKind(kind: ConnectorKind) {
    setConnectorKind(kind);
    setConnectorConfig(JSON.stringify(CONNECTOR_TEMPLATES[kind], null, 2));
  }

  async function selectSource(source: DataSource) {
    setSelectedId(source.id);
    try {
      await loadRuns(source.id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "加载同步记录失败");
    }
  }

  async function createSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    try {
      const created = await api.createDataSource({
        name: String(data.get("name") ?? "").trim(),
        kind: connectorKind,
        config: readConnectorConfig(),
        knowledge_base_id: String(data.get("knowledge_base_id") ?? ""),
        sync_mode: String(data.get("sync_mode") ?? "incremental") as "full" | "incremental",
        schedule: String(data.get("schedule") ?? "").trim() || "manual",
      });
      form.reset();
      changeConnectorKind("filesystem");
      setDialogOpen(false);
      const list = await loadSources();
      const next = list.find((item) => item.id === created.id) ?? created;
      await selectSource(next);
      notify(`数据源已创建：${created.name}`);
    } catch (error) {
      notify(error instanceof Error ? error.message : "创建数据源失败");
    }
  }

  async function syncSource(source: DataSource, background: boolean) {
    setBusy(true);
    try {
      if (background) {
        const queued = await api.queueDataSourceSync(source.id);
        notify(`已提交后台同步：${queued.workflow_id}`);
      } else {
        const result = await api.syncDataSource(source.id);
        notify(`同步 ${result.status}：新增 ${result.report.added}，更新 ${result.report.modified}`);
      }
      await loadSources();
      await loadRuns(source.id);
    } catch (error) {
      notify(error instanceof Error ? error.message : "同步失败");
    } finally {
      setBusy(false);
    }
  }

  async function toggleSource(source: DataSource) {
    const next = source.status === "active" ? "paused" : "active";
    try {
      await api.updateDataSource(source.id, { status: next });
      await loadSources();
      notify(next === "paused" ? "数据源已暂停" : "数据源已恢复");
    } catch (error) {
      notify(error instanceof Error ? error.message : "状态更新失败");
    }
  }

  async function removeSource(source: DataSource) {
    if (!window.confirm(`删除数据源「${source.name}」？已进入知识库的文档不会被删除。`)) return;
    try {
      await api.deleteDataSource(source.id);
      setSelectedId("");
      setRuns([]);
      await loadSources();
      notify("数据源已删除");
    } catch (error) {
      notify(error instanceof Error ? error.message : "删除失败");
    }
  }

  return (
    <section className="cx-admin">
      <PageHeader
        title="数据源"
        subtitle="连接业务系统并管理同步、解析和索引。"
        actions={
          <PrimaryButton onClick={() => setDialogOpen(true)}>
            <Icon name="plus" size={15} />
            新建数据源
          </PrimaryButton>
        }
      />

      <div className="cx-layout">
        <div className="cx-stack">
          <ContentPanel
            title="同步与索引流水线"
            detail="来源状态、处理进度、失败节点和重试动作集中在一处。"
            actions={
              <button
                className="cx-link"
                type="button"
                onClick={() =>
                  void Promise.all([loadSources(), selected ? loadRuns(selected.id) : Promise.resolve()]).catch(
                    (error: unknown) => notify(error instanceof Error ? error.message : "刷新失败"),
                  )
                }
              >
                刷新
              </button>
            }
          >
            <div className="cx-admin-current">
              <span>
                当前选择：<strong>{selected?.name ?? "未选择数据源"}</strong>
              </span>
              <span>{selected ? `${CONNECTOR_LABELS[selected.kind as ConnectorKind] ?? selected.kind} · ${knowledgeBaseName(selected.knowledge_base_id)}` : "从下方列表选择来源"}</span>
            </div>

            {selected === null ? (
              <EmptyHint>选择数据源后展示同步流水线与失败节点。</EmptyHint>
            ) : (
              <div className="cx-admin-pipeline">
                <StepCard
                  index="01"
                  title="连接数据源"
                  detail={selected.last_error ? `连接异常：${selected.last_error}` : "已记录输入、输出与执行耗时"}
                  state={latestRun ? "已完成" : "待执行"}
                  tone={latestRun ? "ok" : "warn"}
                />
                <StepCard
                  index="02"
                  title={selected.sync_mode === "full" ? "全量同步" : "增量同步"}
                  detail={
                    latestRun
                      ? `发现 ${latestRun.discovered} · 新增 ${latestRun.added} · 更新 ${latestRun.modified}`
                      : "已记录输入、输出与执行耗时"
                  }
                  state={latestRun ? runLabel(latestRun.status) : "待执行"}
                  tone={latestRun ? runTone(latestRun.status) : "warn"}
                />
                <StepCard
                  index="03"
                  title="解析与切分"
                  detail="已记录输入、输出与执行耗时"
                  state={latestRun && runTone(latestRun.status) === "ok" ? "已完成" : "待执行"}
                  tone={latestRun && runTone(latestRun.status) === "ok" ? "ok" : "warn"}
                />
                <StepCard
                  index="04"
                  title="向量 / 全文索引"
                  detail="已记录输入、输出与执行耗时"
                  state={latestRun && runTone(latestRun.status) === "ok" ? "已完成" : "待执行"}
                  tone={latestRun && runTone(latestRun.status) === "ok" ? "ok" : "warn"}
                />
              </div>
            )}
          </ContentPanel>

          <ContentPanel title="已配置数据源" detail="按连接器与目标知识库组织。">
            <SearchField value={query} onChange={setQuery} placeholder="搜索数据源或连接器" />
            <ul className="cx-admin-list" style={{ marginTop: 12 }}>
              {visible.map((source) => {
                const failed = Boolean(source.last_error);
                return (
                  <li key={source.id} className={selected?.id === source.id ? "is-active" : undefined}>
                    <DataRow
                      name={source.name}
                      detail={`${CONNECTOR_LABELS[source.kind as ConnectorKind] ?? source.kind} · ${knowledgeBaseName(source.knowledge_base_id)} · ${source.resource_count} 个资源`}
                      state={failed ? "异常" : source.status === "active" ? "正常" : "已暂停"}
                      tone={failed ? "bad" : source.status === "active" ? "ok" : "neutral"}
                      action="选择"
                      onAction={() => void selectSource(source)}
                    />
                  </li>
                );
              })}
              {visible.length === 0 ? (
                <EmptyHint>
                  {sources.length === 0 ? "还没有数据源，点击右上角新建。" : "没有匹配的数据源。"}
                </EmptyHint>
              ) : null}
            </ul>
          </ContentPanel>

          <ContentPanel title="同步运行" detail={selected ? `${selected.name} · 最近 ${runs.length} 次` : "选择数据源后展示同步记录。"}>
            {selected === null || runs.length === 0 ? (
              <EmptyHint>{selected ? "暂无同步记录。" : "先选择一个数据源。"}</EmptyHint>
            ) : (
              <div className="cx-stack-sm">
                {runs.map((run) => (
                  <DataRow
                    key={run.id}
                    name={`${formatDateTime(run.started_at)} · ${run.duration_ms}ms`}
                    detail={`发现 ${run.discovered} · 新增 ${run.added} · 更新 ${run.modified} · 删除 ${run.deleted} · 跳过 ${run.skipped} · 失败 ${run.failed}${run.error ? ` · ${run.error}` : ""}`}
                    state={runLabel(run.status)}
                    tone={runTone(run.status)}
                  />
                ))}
              </div>
            )}
          </ContentPanel>
        </div>

        <div className="cx-stack">
          <ContentPanel title="节点详情" detail="选中步骤后可查看参数、结果和失败原因。">
            {selected === null ? (
              <EmptyHint>选择数据源查看节点详情。</EmptyHint>
            ) : (
              <>
                <FactList
                  facts={[
                    { label: "连接器", value: CONNECTOR_LABELS[selected.kind as ConnectorKind] ?? selected.kind },
                    { label: "目标知识库", value: knowledgeBaseName(selected.knowledge_base_id) },
                    { label: "同步模式", value: selected.sync_mode === "full" ? "全量" : "增量" },
                    { label: "调度", value: selected.schedule || "manual" },
                    { label: "最近同步", value: formatDateTime(selected.last_sync_at) },
                    { label: "检查点", value: selected.checkpoint_cursor ? shortId(selected.checkpoint_cursor) : "—" },
                  ]}
                />
                {latestRun ? (
                  <>
                    <div className="cx-admin-actions">
                      <StatePill label={runLabel(latestRun.status)} tone={runTone(latestRun.status)} />
                      <span className="cx-admin-chart-value">{latestRun.duration_ms}ms</span>
                    </div>
                    {latestRun.error ? <p className="cx-empty">{latestRun.error}</p> : null}
                  </>
                ) : null}

                <div className="cx-admin-actions">
                  <PrimaryButton disabled={busy} onClick={() => void syncSource(selected, false)}>
                    立即同步
                  </PrimaryButton>
                  <button className="cx-secondary-button" type="button" disabled={busy} onClick={() => void syncSource(selected, true)}>
                    后台同步
                  </button>
                  <button className="cx-secondary-button" type="button" onClick={() => void toggleSource(selected)}>
                    {selected.status === "active" ? "暂停" : "恢复"}
                  </button>
                  <button className="cx-secondary-button" type="button" onClick={() => void removeSource(selected)}>
                    删除
                  </button>
                </div>
              </>
            )}
          </ContentPanel>
        </div>
      </div>

      {dialogOpen ? (
        <dialog className="cx-admin-dialog" open>
          <form onSubmit={createSource}>
            <div className="dialog-head">
              <div>
                <span className="eyebrow">新来源</span>
                <h2>新建数据源</h2>
              </div>
              <button className="icon-button" type="button" onClick={() => setDialogOpen(false)} aria-label="关闭">
                <Icon name="close" size={16} />
              </button>
            </div>
            <label>
              名称
              <input name="name" required minLength={2} maxLength={120} placeholder="例如：公司政策目录" />
            </label>
            <label>
              连接器
              <select value={connectorKind} onChange={(event) => changeConnectorKind(event.target.value as ConnectorKind)}>
                {(Object.keys(CONNECTOR_LABELS) as ConnectorKind[]).map((kind) => (
                  <option key={kind} value={kind}>{CONNECTOR_LABELS[kind]}</option>
                ))}
              </select>
            </label>
            <label>
              目标知识库
              <select name="knowledge_base_id" required defaultValue="">
                <option value="" disabled>选择知识库</option>
                {knowledgeBases.map((kb) => (
                  <option key={kb.id} value={kb.id}>{kb.name}</option>
                ))}
              </select>
            </label>
            <div className="ds-grid">
              <label>
                同步模式
                <select name="sync_mode" defaultValue="incremental">
                  <option value="incremental">增量</option>
                  <option value="full">全量</option>
                </select>
              </label>
              <label>
                调度
                <input name="schedule" defaultValue="manual" placeholder="manual / cron" />
              </label>
            </div>
            <label>
              连接器配置 JSON
              <textarea rows={9} spellCheck={false} required value={connectorConfig} onChange={(event) => setConnectorConfig(event.target.value)} />
            </label>
            <p className="workflow-hint">凭证只写环境变量名（如 token_env、dsn_env），不要写明文。</p>
            <div className="dialog-actions">
              <button className="button subtle" type="button" onClick={() => setDialogOpen(false)}>取消</button>
              <button className="button primary" type="submit" disabled={knowledgeBases.length === 0}>创建数据源</button>
            </div>
            {knowledgeBases.length === 0 ? <p className="workflow-hint">还没有知识库，请先在知识库页创建。</p> : null}
          </form>
        </dialog>
      ) : null}
    </section>
  );
}
