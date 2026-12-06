import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type { AgentMemoryRecord, ContextEntity, ContextFact } from "../../types";
import { fmtTime, statusMeta, toast } from "../../ui";
import { client } from "../api";
import { useConfirm } from "../confirm";
import { navigate } from "../router";
import {
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  Input,
  LoadingState,
  PageHead,
  Select,
  Textarea,
  type SelectOption,
} from "../ui";
import { ContextWorkspaceNav } from "../ContextWorkspaceNav";

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

type TraceRecord = Record<string, unknown>;

function traceText(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

function traceEntityLabel(item: TraceRecord): string {
  const entity = item.entity as TraceRecord | undefined;
  return (
    traceText(entity?.name) ||
    traceText(item.name) ||
    traceText(item.entity_id) ||
    traceText(item.item_id) ||
    "未命名实体"
  );
}

function traceDetail(item: TraceRecord): string {
  return (
    traceText(item.detail) ||
    traceText(item.summary) ||
    traceText(item.quote) ||
    traceText(item.description) ||
    traceText(item.source_id) ||
    traceText(item.ref) ||
    "—"
  );
}

function traceTime(item: TraceRecord): string {
  return traceText(item.created_at) || traceText(item.at) || traceText(item.updated_at);
}

function traceKind(item: TraceRecord): string {
  return (
    traceText(item.kind) ||
    traceText(item.source_type) ||
    traceText(item.type) ||
    traceText(item.status) ||
    "记录"
  );
}

export function MemoryPage() {
  const confirm = useConfirm();
  const [facts, setFacts] = useState<ContextFact[]>([]);
  const [entities, setEntities] = useState<ContextEntity[]>([]);
  const [memories, setMemories] = useState<AgentMemoryRecord[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [traceMemory, setTraceMemory] = useState<AgentMemoryRecord | null>(null);
  const [traceData, setTraceData] = useState<{
    entities: TraceRecord[];
    provenance: TraceRecord[];
    history: TraceRecord[];
  } | null>(null);
  const [traceLoading, setTraceLoading] = useState(false);
  const [traceError, setTraceError] = useState<string | null>(null);
  const requestId = useRef(0);

  const load = useCallback(async (entity: string, alive: () => boolean) => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    const params = new URLSearchParams();
    if (entity) params.set("entity", entity);
    params.set("limit", "50");
    const [factResult, entityResult, memoryResult] = await Promise.allSettled([
      client.request<ContextFact[]>(`/context/facts?${params.toString()}`),
      client.request<ContextEntity[]>("/context/entities?q=&limit=100"),
      client.request<AgentMemoryRecord[]>("/memories/me"),
    ]);
    if (!alive() || request !== requestId.current) return;
    if (factResult.status === "fulfilled") setFacts(factResult.value);
    if (entityResult.status === "fulfilled") setEntities(entityResult.value);
    if (memoryResult.status === "fulfilled") setMemories(memoryResult.value);
    const failure =
      factResult.status === "rejected" ? factResult.reason
        : entityResult.status === "rejected" ? entityResult.reason
          : memoryResult.status === "rejected" ? memoryResult.reason
            : null;
    setError(failure ? messageOf(failure) : null);
    setLoading(false);
  }, []);

  useEffect(() => {
    let live = true;
    void load(query, () => live);
    return () => { live = false; };
  }, [load, query, refreshKey]);

  useEffect(() => {
    if (!traceMemory) {
      setTraceData(null);
      setTraceError(null);
      return;
    }
    let live = true;
    const id = encodeURIComponent(traceMemory.id);
    setTraceLoading(true);
    setTraceError(null);
    Promise.allSettled([
      client.request<{ items?: TraceRecord[] }>(`/memories/${id}/entities`),
      client.request<{ items?: TraceRecord[] }>(`/memories/${id}/provenance`),
      client.request<{ items?: TraceRecord[] }>(`/memories/${id}/history`),
    ])
      .then((results) => {
        if (!live) return;
        const [entitiesResult, provenanceResult, historyResult] = results;
        const failures = [
          entitiesResult.status === "rejected" ? "实体" : "",
          provenanceResult.status === "rejected" ? "来源" : "",
          historyResult.status === "rejected" ? "历史" : "",
        ].filter(Boolean);
        setTraceData({
          entities: entitiesResult.status === "fulfilled" ? entitiesResult.value.items ?? [] : [],
          provenance: provenanceResult.status === "fulfilled" ? provenanceResult.value.items ?? [] : [],
          history: historyResult.status === "fulfilled" ? historyResult.value.items ?? [] : [],
        });
        setTraceError(failures.length > 0 ? `以下溯源数据不可用：${failures.join(" / ")}` : null);
      })
      .finally(() => {
        if (live) setTraceLoading(false);
      });
    return () => {
      live = false;
    };
  }, [traceMemory]);

  function submitQuery(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("q") ?? "").trim();
    setQuery(value);
    setRefreshKey((current) => current + 1);
  }

  async function createMemory(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const content = String(fields.get("content") ?? "").trim();
    const kind = String(fields.get("kind") ?? "user") as "user" | "feedback" | "project" | "reference";
    if (!content) return;
    setBusy("保存记忆");
    setError(null);
    try {
      await client.request<AgentMemoryRecord>("/memories", { method: "POST", body: { content, kind } });
      setRefreshKey((current) => current + 1);
      toast("记忆已保存", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function deleteMemory(memory: AgentMemoryRecord) {
    if (busy) return;
    const text = memory.content.trim();
    const preview = text.length > 60 ? `${text.slice(0, 60)}…` : text;
    const ok = await confirm({
      title: "忘记这条长期记忆？",
      body: `将忘记：\n\n「${preview || "（空内容）"}」\n\n后续 Agent 不会再使用它，此操作无法撤销。`,
      confirmLabel: "忘记",
      tone: "danger",
    });
    if (!ok) return;
    setBusy("删除记忆");
    setError(null);
    try {
      await client.request<null>(`/memories/${encodeURIComponent(memory.id)}`, { method: "DELETE" });
      setRefreshKey((current) => current + 1);
      toast("记忆已删除", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function addAlias(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const entityId = String(fields.get("entity_id") ?? "").trim();
    const alias = String(fields.get("alias") ?? "").trim();
    if (!entityId || !alias) return;
    setBusy("添加别名");
    setError(null);
    try {
      await client.request<{ entity_id: string; alias: string }>(
        `/context/entities/${encodeURIComponent(entityId)}/aliases`,
        { method: "POST", body: { alias } },
      );
      setRefreshKey((current) => current + 1);
      toast("别名已添加", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  async function mergeEntity(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const targetId = String(fields.get("target_id") ?? "").trim();
    const sourceId = String(fields.get("source_id") ?? "").trim();
    if (!targetId || !sourceId || targetId === sourceId) {
      toast("请选择两个不同的实体", "error");
      return;
    }
    const sourceName = entities.find((entity) => entity.id === sourceId)?.name ?? sourceId;
    const targetName = entities.find((entity) => entity.id === targetId)?.name ?? targetId;
    const ok = await confirm({
      title: "合并实体？",
      body: `合并后，来源实体「${sourceName}」的事实会转移到保留实体「${targetName}」，且不可撤销。`,
      confirmLabel: "合并实体",
      tone: "danger",
    });
    if (!ok) return;
    setBusy("合并实体");
    setError(null);
    try {
      await client.request<{ entity_id: string; source_entity_id: string; facts_repointed: number }>(
        `/context/entities/${encodeURIComponent(targetId)}/merge`,
        { method: "POST", body: { source_entity_id: sourceId } },
      );
      setRefreshKey((current) => current + 1);
      toast("实体已合并", "ok");
    } catch (cause) {
      setError(messageOf(cause));
    } finally {
      setBusy(null);
    }
  }

  const entityOptions: SelectOption[] = entities.map((entity) => ({
    value: entity.id,
    label: entity.name,
  }));

  return (
    <section className="view active" data-panel="memory">
      <PageHead
        title="上下文与记忆"
        description="查询企业事实、实体与别名，维护 Agent 长期记忆的准确性。"
        actions={<>
          <Button onClick={() => navigate("memory-internals")}>实现原理</Button>
          <Button onClick={() => setRefreshKey((current) => current + 1)}>刷新</Button>
        </>}
      />

      <ContextWorkspaceNav active="memory" />

      {error && <ErrorState message={error} retry={() => setRefreshKey((current) => current + 1)} />}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      <form className="ep-filter" onSubmit={submitQuery}>
        <Input
          name="q"
          aria-label="查询事实"
          defaultValue={query}
          placeholder="按实体或谓词查询，例如 客户：续约"
        />
        <Button variant="primary" type="submit">查询事实</Button>
      </form>

      {loading ? (
        <section className="panel"><div className="panel-body"><LoadingState label="正在加载上下文与记忆" rows={4} /></div></section>
      ) : (
        <>
          <section className="panel ep-panel">
            <div className="panel-head"><h2>Agent 长期记忆</h2></div>
            <form className="ep-form" onSubmit={createMemory}>
              <Textarea
                label="记忆内容"
                name="content"
                required
                minLength={8}
                maxLength={2000}
                placeholder="只保存跨会话仍有价值的信息，例如稳定偏好、项目约定或外部系统用途"
              />
              <Select
                label="类型"
                name="kind"
                defaultValue="user"
                options={[
                  { value: "user", label: "用户画像" },
                  { value: "feedback", label: "行为反馈" },
                  { value: "project", label: "项目动态" },
                  { value: "reference", label: "外部引用" },
                ]}
              />
              <div className="ep-form-actions">
                <Button variant="primary" type="submit" disabled={Boolean(busy)}>保存记忆</Button>
              </div>
            </form>
            {memories.length === 0 ? (
              <div className="panel-body">
                <EmptyState
                  title="还没有长期记忆"
                  description="任务完成后会自动提取高置信度的跨会话信息；也可以在上方手工保存一条。"
                />
              </div>
            ) : (
              <DataTable<AgentMemoryRecord>
                columns={[
                  { key: "kind", header: "类型", render: (memory) => <span className="chip">{memory.kind}</span> },
                  { key: "content", header: "内容", render: (memory) => memory.content },
                  {
                    key: "confidence",
                    header: "置信度",
                    render: (memory) => `${Math.round((Number(memory.confidence) || 0) * 100)}%`,
                  },
                  { key: "source", header: "来源", render: (memory) => memory.source },
                  { key: "created_at", header: "创建时间", render: (memory) => fmtTime(memory.created_at) },
                  {
                    key: "actions",
                    header: "操作",
                    render: (memory) => (
                      <div className="row" style={{ gap: 4 }}>
                        <Button size="sm" onClick={() => setTraceMemory(memory)}>溯源</Button>
                        <Button size="sm" variant="danger" disabled={Boolean(busy)} onClick={() => void deleteMemory(memory)}>忘记</Button>
                      </div>
                    ),
                  },
                ]}
                rows={memories}
                rowKey={(memory) => memory.id}
              />
            )}
          </section>

          {traceMemory ? (
            <section className="panel ep-panel cw-trace">
              <div className="panel-head">
                <h2>记忆溯源</h2>
                <span className="more">
                  <button type="button" className="link-btn" onClick={() => setTraceMemory(null)}>
                    关闭
                  </button>
                </span>
              </div>
              <div className="panel-body">
                <dl className="cw-doc-kv">
                  <dt>记忆</dt>
                  <dd>{traceMemory.content}</dd>
                  <dt>类型 / 来源</dt>
                  <dd>
                    {traceMemory.kind} · {traceMemory.source} · 置信度{" "}
                    {Math.round((Number(traceMemory.confidence) || 0) * 100)}%
                  </dd>
                  <dt>过期</dt>
                  <dd>{traceMemory.expires_at ? fmtTime(traceMemory.expires_at) : "长期"}</dd>
                </dl>
                {traceLoading ? (
                  <LoadingState label="正在读取关联实体、来源与历史" rows={3} />
                ) : (
                  <>
                    {traceError ? <p className="cw-notice">{traceError}</p> : null}
                    <div className="cw-trace-grid">
                      <div className="cw-trace-block">
                        <h3>关联实体（{traceData?.entities.length ?? 0}）</h3>
                        {(traceData?.entities.length ?? 0) === 0 ? (
                          <p className="cw-note">没有可见的关联实体；不可见实体已被服务端 ACL 过滤。</p>
                        ) : (
                          (traceData?.entities ?? []).map((item, index) => (
                            <div key={`${traceEntityLabel(item)}-${index}`} className="cw-trace-item">
                              <strong>{traceEntityLabel(item)}</strong>
                              <span className="chip">{traceKind(item)}</span>
                              <p>{traceDetail(item)}</p>
                            </div>
                          ))
                        )}
                      </div>
                      <div className="cw-trace-block">
                        <h3>来源（{traceData?.provenance.length ?? 0}）</h3>
                        {(traceData?.provenance.length ?? 0) === 0 ? (
                          <p className="cw-note">没有来源记录；未提供不等同于来源不存在。</p>
                        ) : (
                          (traceData?.provenance ?? []).map((item, index) => (
                            <div key={`${traceKind(item)}-${index}`} className="cw-trace-item">
                              <strong>{traceKind(item)}</strong>
                              {traceTime(item) ? <span className="cw-trace-time">{fmtTime(traceTime(item))}</span> : null}
                              <p>{traceDetail(item)}</p>
                            </div>
                          ))
                        )}
                      </div>
                      <div className="cw-trace-block">
                        <h3>版本历史（{traceData?.history.length ?? 0}）</h3>
                        {(traceData?.history.length ?? 0) === 0 ? (
                          <p className="cw-note">没有历史记录；仅所有者可读。</p>
                        ) : (
                          (traceData?.history ?? []).map((item, index) => (
                            <div key={`${traceKind(item)}-${index}`} className="cw-trace-item">
                              <strong>{traceKind(item)}</strong>
                              {traceTime(item) ? <span className="cw-trace-time">{fmtTime(traceTime(item))}</span> : null}
                              <p>{traceDetail(item)}</p>
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  </>
                )}
                <p className="cw-note" style={{ padding: "8px 0 0" }}>
                  实体、来源与历史分别来自 `/memories/{"{id}"}/entities`、`/provenance`、`/history`；
                  某一分区失败时只标记该分区，不用其他数据补位。
                </p>
              </div>
            </section>
          ) : null}

          <section className="panel ep-panel">
            <div className="panel-head"><h2>事实</h2></div>
            {facts.length === 0 ? (
              <div className="panel-body"><EmptyState title="暂无事实" description="当知识库文档被抽取后，事实会出现在这里" /></div>
            ) : (
              <DataTable<ContextFact>
                columns={[
                  { key: "subject", header: "主体", render: (fact) => <strong>{fact.subject}</strong> },
                  { key: "predicate", header: "谓词", render: (fact) => <code>{fact.predicate}</code> },
                  { key: "object", header: "客体", render: (fact) => fact.object || "—" },
                  {
                    key: "confidence",
                    header: "置信度",
                    render: (fact) => `${Math.round((Number(fact.confidence) || 0) * 100)}%`,
                  },
                  {
                    key: "status",
                    header: "状态",
                    render: (fact) => {
                      const meta = statusMeta(fact.status);
                      return <span className={"chip" + (meta.tone ? " " + meta.tone : "")}>{meta.label}</span>;
                    },
                  },
                  {
                    key: "validity",
                    header: "有效期",
                    render: (fact) => `${fmtTime(fact.valid_from)}${fact.valid_to ? ` → ${fmtTime(fact.valid_to)}` : ""}`,
                  },
                  { key: "evidence", header: "证据", render: (fact) => (fact.evidence ?? []).length },
                ]}
                rows={facts}
                rowKey={(fact) => fact.id}
              />
            )}
          </section>

          <section className="panel ep-panel">
            <div className="panel-head"><h2>实体</h2></div>
            {entities.length === 0 ? (
              <div className="panel-body">
                <EmptyState
                  title="还没有实体"
                  description="文档完成实体抽取后，这里会出现可查询、可合并的实体与别名。"
                />
              </div>
            ) : (
              <DataTable<ContextEntity>
                columns={[
                  { key: "name", header: "实体", render: (entity) => <strong>{entity.name}</strong> },
                  { key: "type", header: "类型", render: (entity) => <span className="chip">{entity.type}</span> },
                  { key: "aliases", header: "别名", render: (entity) => (entity.aliases ?? []).join("、") || "—" },
                ]}
                rows={entities}
                rowKey={(entity) => entity.id}
              />
            )}
          </section>

          <div className="ep-grid-2">
            <section className="panel ep-panel">
              <div className="panel-head"><h2>新增别名</h2></div>
              <form className="ep-form" onSubmit={addAlias}>
                <Select label="实体" name="entity_id" required options={entityOptions} />
                <Input label="别名" name="alias" required placeholder="例如：ACME 中国" />
                <div className="ep-form-actions">
                  <Button type="submit" disabled={Boolean(busy)}>添加别名</Button>
                </div>
              </form>
            </section>
            <section className="panel ep-panel">
              <div className="panel-head"><h2>合并实体</h2></div>
              <form className="ep-form" onSubmit={mergeEntity}>
                <Select label="保留实体" name="target_id" required options={entityOptions} />
                <Select label="合并来源" name="source_id" required options={entityOptions} />
                <div className="ep-form-actions">
                  <Button variant="danger" type="submit" disabled={Boolean(busy)}>确认合并</Button>
                </div>
              </form>
              <p className="ep-muted">合并会把来源实体的全部事实转移到保留实体，操作不可撤销。</p>
            </section>
          </div>
        </>
      )}
    </section>
  );
}
