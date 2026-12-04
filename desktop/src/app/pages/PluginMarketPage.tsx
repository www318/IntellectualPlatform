import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type {
  PluginInstallJob,
  PluginItem,
  PluginMarketListing,
  PluginSubmission,
  PluginVersionItem,
} from "../../types";
import { fmtTime, toast } from "../../ui";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";
import { DataTable } from "../ui";
import {
  createMarketplaceSubmission,
  decideMarketplaceSubmission,
  installPlugin,
  listMarketplaceListings,
  listMarketplaceSubmissions,
  listPluginVersions,
  listPlugins,
  pollPluginJob,
  publishMarketplaceSubmission,
} from "../plugins-api";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function submissionChip(status: string): { label: string; tone: string } {
  switch (status) {
    case "approved":
    case "published":
      return { label: status === "published" ? "已发布" : "已通过", tone: "ok" };
    case "rejected":
      return { label: "已驳回", tone: "danger" };
    case "in_review":
      return { label: "审核中", tone: "warn" };
    case "withdrawn":
      return { label: "已撤回", tone: "" };
    default:
      return { label: "已提交", tone: "" };
  }
}

export function PluginMarketPage() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");

  const [listings, setListings] = useState<PluginMarketListing[]>([]);
  const [submissions, setSubmissions] = useState<PluginSubmission[]>([]);
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [versions, setVersions] = useState<PluginVersionItem[]>([]);
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [submitOpen, setSubmitOpen] = useState(false);
  const requestId = useRef(0);
  const alive = useRef(true);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const [listingList, pluginList, submissionList] = await Promise.all([
        listMarketplaceListings(),
        listPlugins(),
        canManage ? listMarketplaceSubmissions() : Promise.resolve([]),
      ]);
      if (request !== requestId.current) return;
      setListings(listingList);
      setPlugins(pluginList);
      setSubmissions(submissionList);
    } catch (cause) {
      if (request !== requestId.current) return;
      // 市场后端未启用（PLG-11 之前）时页面不整体崩掉：目录显示空态。
      const text = message(cause);
      setListings([]);
      setError(text.includes("404") || text.includes("Not Found")
        ? "市场目录暂不可用"
        : text);
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, [canManage]);

  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
      requestId.current += 1;
    };
  }, [load]);

  async function loadVersions(pluginId: string) {
    if (!pluginId) {
      setVersions([]);
      return;
    }
    try {
      setVersions(await listPluginVersions(pluginId));
    } catch (cause) {
      toast(`读取版本：${message(cause)}`, "error");
    }
  }

  async function runInstall(listing: PluginMarketListing) {
    if (busy) return;
    setBusy(`安装 ${listing.title}`);
    setError(null);
    try {
      const accepted = await installPlugin(listing.plugin_id, {
        idempotency_key: `market:${listing.id}:${Date.now()}`,
        source: "marketplace",
      });
      const job: PluginInstallJob = await pollPluginJob(
        accepted.job_id,
        undefined,
        { isAlive: () => alive.current },
      );
      if (job.status === "succeeded") {
        toast(`「${listing.title}」安装完成`, "ok");
      } else {
        throw new Error(job.error || job.status);
      }
    } catch (cause) {
      const text = `安装「${listing.title}」：${message(cause)}`;
      if (alive.current) {
        setError(text);
        toast(text, "error");
      }
    } finally {
      if (alive.current) setBusy(null);
    }
  }

  async function submitListing(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const pluginId = String(form.get("plugin_id") ?? "");
    const versionId = String(form.get("version_id") ?? "");
    const note = String(form.get("note") ?? "").trim();
    if (!pluginId) {
      toast("请选择要上架的插件", "error");
      return;
    }
    setBusy("提交上架申请");
    try {
      const submission = await createMarketplaceSubmission({
        plugin_id: pluginId,
        version_id: versionId || undefined,
        note: note || undefined,
      });
      toast(`已提交（${submission.status}）`, "ok");
      setSubmitOpen(false);
      setSubmissions(await listMarketplaceSubmissions());
    } catch (cause) {
      const text = `提交上架：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function decide(submission: PluginSubmission, decision: "approved" | "rejected") {
    if (busy) return;
    if (decision === "rejected") {
      const ok = await confirm({
        title: "驳回上架申请？",
        body: `将驳回插件 ${submission.plugin_id} 的上架申请。`,
        confirmLabel: "驳回",
        tone: "danger",
      });
      if (!ok) return;
    }
    setBusy(decision === "approved" ? "通过审核" : "驳回");
    try {
      const updated = await decideMarketplaceSubmission(submission.id, {
        decision,
        idempotency_key: `decision:${submission.id}:${decision}`,
      });
      setSubmissions((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      toast(decision === "approved" ? "已通过审核" : "已驳回", "ok");
      await load();
    } catch (cause) {
      const text = `审核：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function publish(submission: PluginSubmission) {
    if (busy) return;
    setBusy("发布");
    try {
      const updated = await publishMarketplaceSubmission(submission.id, {
        idempotency_key: `publish:${submission.id}`,
      });
      setSubmissions((current) =>
        current.map((item) => (item.id === updated.id ? updated : item)),
      );
      toast("已发布到市场", "ok");
      await load();
    } catch (cause) {
      const text = `发布：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  const categories = Array.from(
    new Set(listings.map((listing) => listing.category).filter(Boolean)),
  ).sort();
  const needle = search.trim().toLowerCase();
  const visible = listings.filter((listing) => {
    if (category && listing.category !== category) return false;
    if (!needle) return true;
    return `${listing.title} ${listing.summary} ${listing.category}`
      .toLowerCase()
      .includes(needle);
  });

  return (
    <section className="view active" data-panel="plugin-market">
      <div className="page-head">
        <div>
          <h1>插件市场</h1>
          <p>浏览租户与公共目录、安装已发布插件、提交上架审核。</p>
        </div>
        <div className="actions">
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="搜索插件…"
            aria-label="搜索插件"
          />
          <select
            value={category}
            onChange={(event) => setCategory(event.target.value)}
            aria-label="分类筛选"
          >
            <option value="">全部分类</option>
            {categories.map((item) => (
              <option key={item} value={item}>{item}</option>
            ))}
          </select>
          <button className="btn" type="button" onClick={() => void load()}>刷新</button>
          {canManage && (
            <button className="btn primary" type="button" onClick={() => setSubmitOpen((value) => !value)}>
              {submitOpen ? "取消" : "＋ 提交上架"}
            </button>
          )}
        </div>
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      {submitOpen && (
        <form className="ep-form" onSubmit={submitListing}>
          <label className="ep-field">
            <span>插件</span>
            <select
              name="plugin_id"
              required
              defaultValue=""
              onChange={(event) => void loadVersions(event.target.value)}
            >
              <option value="" disabled>选择已注册插件…</option>
              {plugins.map((plugin) => (
                <option key={plugin.id} value={plugin.id}>
                  {plugin.name}（{plugin.key}）
                </option>
              ))}
            </select>
          </label>
          <label className="ep-field">
            <span>版本</span>
            <select name="version_id" defaultValue="">
              <option value="">最新已安装 / 登记版本</option>
              {versions.map((version) => (
                <option key={version.id} value={version.id}>
                  v{version.version}（{version.status}）
                </option>
              ))}
            </select>
          </label>
          <label className="ep-field">
            <span>提交说明</span>
            <textarea name="note" rows={3} placeholder="版本亮点、依赖与权限说明" />
          </label>
          <div className="ep-form-actions">
            <button className="btn primary" type="submit" disabled={Boolean(busy)}>提交上架</button>
          </div>
        </form>
      )}

      {loading ? (
        <section className="panel">
          <div className="panel-body ep-loading">加载中…</div>
        </section>
      ) : (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>目录</h2>
            <span className="more">{visible.length} 个</span>
          </div>
          {visible.length === 0 ? (
            <div className="panel-body">
              <div className="empty">
                <div className="empty-mark">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.7}>
                    <path d="M4 6h16M4 12h16M4 18h10" />
                  </svg>
                </div>
                <strong>市场暂无插件</strong>
                <p>提交上架并通过审核后，插件会出现在这里。</p>
              </div>
            </div>
          ) : (
            <DataTable<PluginMarketListing>
              columns={[
                {
                  key: "title",
                  header: "名称",
                  render: (listing) => (
                    <>
                      <strong>{listing.title}</strong>
                      <div className="ep-muted">{listing.summary}</div>
                    </>
                  ),
                },
                { key: "category", header: "分类", render: (listing) => listing.category || "—" },
                { key: "latest_version", header: "版本", render: (listing) => (listing.latest_version ? `v${listing.latest_version}` : "—") },
                { key: "publisher", header: "发布方", render: (listing) => listing.publisher || "—" },
                {
                  key: "visibility",
                  header: "可见性",
                  render: (listing) => (
                    <>
                      <span className="chip">{listing.visibility}</span>{" "}
                      {listing.published
                        ? <span className="chip ok">已发布</span>
                        : <span className="chip">未发布</span>}
                    </>
                  ),
                },
                { key: "updated_at", header: "更新", render: (listing) => fmtTime(listing.updated_at) },
                {
                  key: "actions",
                  header: "操作",
                  cellClassName: "ep-actions-cell",
                  render: (listing) => (
                    <button
                      className="btn small primary"
                      type="button"
                      disabled={Boolean(busy) || !canManage}
                      onClick={() => void runInstall(listing)}
                    >
                      安装
                    </button>
                  ),
                },
              ]}
              rows={visible}
              rowKey={(listing) => listing.id}
            />
          )}
        </section>
      )}

      {canManage && submissions.length > 0 && (
        <section className="panel ep-panel">
          <div className="panel-head">
            <h2>上架审核</h2>
            <span className="more">{submissions.length} 条</span>
          </div>
          <div className="panel-body">
            <div className="admin-list">
              {submissions.map((submission) => {
                const chip = submissionChip(submission.status);
                const pending = submission.status === "submitted" || submission.status === "in_review";
                const approved = submission.status === "approved";
                return (
                  <div className="admin-row" key={submission.id}>
                    <div className="admin-row-main">
                      <div className="mono">{submission.plugin_id.slice(0, 8)} · {submission.status}</div>
                      <div className="ep-muted">
                        {submission.note || "（无说明）"} · {fmtTime(submission.created_at)}
                      </div>
                    </div>
                    <div className="admin-row-actions">
                      <span className={`chip${chip.tone ? ` ${chip.tone}` : ""}`}>{chip.label}</span>
                      {pending && (
                        <>
                          <button
                            className="btn small primary"
                            type="button"
                            disabled={Boolean(busy)}
                            onClick={() => void decide(submission, "approved")}
                          >
                            通过
                          </button>
                          <button
                            className="btn small danger"
                            type="button"
                            disabled={Boolean(busy)}
                            onClick={() => void decide(submission, "rejected")}
                          >
                            驳回
                          </button>
                        </>
                      )}
                      {approved && (
                        <button
                          className="btn small"
                          type="button"
                          disabled={Boolean(busy)}
                          onClick={() => void publish(submission)}
                        >
                          发布
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </section>
      )}
    </section>
  );
}
