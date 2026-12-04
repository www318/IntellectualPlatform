import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import type {
  PluginAcceptedJob,
  PluginConfigVersion,
  PluginConfigView,
  PluginDetail,
  PluginInstallJob,
  PluginRuntimeView,
  PluginUsageSummary,
  PluginVersionItem,
} from "../../types";
import { routeHash } from "../../router";
import { fmtTime, toast } from "../../ui";
import { useAuth } from "../auth";
import { useConfirm } from "../confirm";
import {
  activatePluginConfigVersion,
  getPlugin,
  getPluginConfig,
  getPluginRuntime,
  getPluginUsage,
  installPlugin,
  isTerminalJob,
  listPluginConfigVersions,
  listPluginJobs,
  listPluginVersions,
  pluginRuntimeAction,
  pollPluginJob,
  putPluginConfig,
  registerPluginVersion,
  syncPluginTools,
  uninstallPlugin,
} from "../plugins-api";
import { goBack } from "../router";
import { client } from "../api";

function message(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

/** secret 引用的展示提示（避免在 JSX 里嵌套引号）。 */
const SECRET_REF_HINT = '{"$secret": "NAME"}';

function stateChip(state: string | undefined): { label: string; tone: string } {
  switch (state) {
    case "running":
      return { label: "运行中", tone: "ok" };
    case "degraded":
      return { label: "降级", tone: "warn" };
    case "failed":
      return { label: "失败", tone: "danger" };
    case "installed":
      return { label: "已安装", tone: "ok" };
    case "validating":
      return { label: "校验中", tone: "" };
    case "stopped":
      return { label: "已停止", tone: "" };
    case "uninstalled":
      return { label: "已卸载", tone: "" };
    default:
      return { label: state || "已注册", tone: "" };
  }
}

function versionChip(status: string): { label: string; tone: string } {
  if (status === "installed") return { label: "已安装", tone: "ok" };
  if (status === "validated") return { label: "已校验", tone: "" };
  if (status === "revoked") return { label: "已吊销", tone: "danger" };
  return { label: status, tone: "" };
}

function mergeJob(list: PluginInstallJob[], job: PluginInstallJob): PluginInstallJob[] {
  const index = list.findIndex((item) => item.id === job.id);
  if (index < 0) return [job, ...list].slice(0, 20);
  const next = [...list];
  next[index] = job;
  return next;
}

export function PluginDetailPage({ pluginId }: { pluginId: string }) {
  const { user } = useAuth();
  const confirm = useConfirm();
  const canManage = (user?.roles ?? []).includes("admin");

  const [detail, setDetail] = useState<PluginDetail | null>(null);
  const [versions, setVersions] = useState<PluginVersionItem[]>([]);
  const [runtime, setRuntime] = useState<PluginRuntimeView | null>(null);
  const [jobs, setJobs] = useState<PluginInstallJob[]>([]);
  const [config, setConfig] = useState<PluginConfigView | null>(null);
  const [configVersions, setConfigVersions] = useState<PluginConfigVersion[]>([]);
  const [usage, setUsage] = useState<PluginUsageSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [versionFormOpen, setVersionFormOpen] = useState(false);
  const requestId = useRef(0);
  const alive = useRef(true);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const [plugin, versionList, runtimeView, jobList, configView, configList] =
        await Promise.all([
          getPlugin(pluginId),
          listPluginVersions(pluginId),
          getPluginRuntime(pluginId),
          listPluginJobs(pluginId),
          getPluginConfig(pluginId),
          listPluginConfigVersions(pluginId),
        ]);
      if (request !== requestId.current) return;
      setDetail(plugin);
      setVersions(versionList);
      setRuntime(runtimeView);
      setJobs(jobList);
      setConfig(configView);
      setConfigVersions(configList);
      void loadUsage();
    } catch (cause) {
      if (request === requestId.current) setError(message(cause));
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, [pluginId]);

  /** 用量面板独立拉取：后端旧版本没有该端点时静默降级。 */
  async function loadUsage() {
    try {
      setUsage(await getPluginUsage(pluginId));
    } catch {
      setUsage(null);
    }
  }

  useEffect(() => {
    alive.current = true;
    if (canManage) void load();
    return () => {
      alive.current = false;
      requestId.current += 1;
    };
  }, [canManage, load]);

  /** 202 → 轮询任务到终态 → 刷新详情。 */
  async function runJob(accepted: PluginAcceptedJob, label: string) {
    setBusy(label);
    setError(null);
    try {
      const job = await pollPluginJob(
        accepted.job_id,
        (tick) => setJobs((current) => mergeJob(current, tick)),
        { isAlive: () => alive.current },
      );
      if (job.status === "succeeded") {
        toast(`${label}完成`, "ok");
      } else {
        const text = `${label}失败：${job.error || job.status}`;
        setError(text);
        toast(text, "error");
      }
      await load();
    } catch (cause) {
      const text = `${label}：${message(cause)}`;
      if (alive.current) {
        setError(text);
        toast(text, "error");
      }
    } finally {
      if (alive.current) setBusy(null);
    }
  }

  async function toggleEnabled() {
    if (!detail || busy) return;
    setBusy(detail.enabled ? "停用插件" : "启用插件");
    try {
      await client.request<PluginDetail>(`/plugins/${encodeURIComponent(pluginId)}`, {
        method: "PATCH",
        body: { enabled: !detail.enabled },
      });
      toast(detail.enabled ? "插件已停用" : "插件已启用", "ok");
      await load();
    } catch (cause) {
      const text = `启停插件：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function runInstall() {
    if (busy) return;
    const accepted = await installPlugin(pluginId).catch((cause) => {
      const text = `安装：${message(cause)}`;
      setError(text);
      toast(text, "error");
      return null;
    });
    if (accepted) await runJob(accepted, "安装");
  }

  async function runUninstall() {
    if (busy) return;
    const ok = await confirm({
      title: "卸载插件？",
      body: `将停止运行并吊销「${detail?.name ?? pluginId}」的当前版本。`,
      confirmLabel: "卸载",
      tone: "danger",
    });
    if (!ok) return;
    const accepted = await uninstallPlugin(pluginId).catch((cause) => {
      const text = `卸载：${message(cause)}`;
      setError(text);
      toast(text, "error");
      return null;
    });
    if (accepted) await runJob(accepted, "卸载");
  }

  async function removePlugin() {
    if (busy) return;
    const ok = await confirm({
      title: "删除插件？",
      body: `将删除「${detail?.name ?? pluginId}」及其注册记录。此操作无法撤销。`,
      confirmLabel: "删除插件",
      tone: "danger",
    });
    if (!ok) return;
    setBusy("删除插件");
    try {
      await client.request<null>(`/plugins/${encodeURIComponent(pluginId)}`, {
        method: "DELETE",
      });
      toast("插件已删除", "ok");
      goBack("plugins");
    } catch (cause) {
      const text = `删除插件：${message(cause)}`;
      setError(text);
      toast(text, "error");
      setBusy(null);
    }
  }

  async function runRuntimeAction(action: "start" | "stop" | "restart") {
    if (busy) return;
    try {
      const accepted = await pluginRuntimeAction(pluginId, action);
      await runJob(accepted, `运行时${action}`);
    } catch (cause) {
      const text = `运行时${action}：${message(cause)}`;
      setError(text);
      toast(text, "error");
    }
  }

  async function runToolsSync() {
    if (busy) return;
    setBusy("同步工具目录");
    try {
      const result = await syncPluginTools(pluginId);
      toast(`已同步 ${result.count} 个工具`, "ok");
      await load();
    } catch (cause) {
      const text = `同步工具：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function registerVersion(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const raw = String(new FormData(event.currentTarget).get("manifest") ?? "").trim();
    let manifest: Record<string, unknown>;
    try {
      manifest = JSON.parse(raw) as Record<string, unknown>;
    } catch {
      toast("清单不是合法 JSON", "error");
      return;
    }
    setBusy("登记版本");
    try {
      await registerPluginVersion(pluginId, { manifest, source: "upload" });
      toast("版本已登记", "ok");
      setVersionFormOpen(false);
      await load();
    } catch (cause) {
      const text = `登记版本：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function saveConfig(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const raw = String(new FormData(event.currentTarget).get("values") ?? "").trim() || "{}";
    let values: Record<string, unknown>;
    try {
      values = JSON.parse(raw) as Record<string, unknown>;
    } catch {
      toast("配置不是合法 JSON", "error");
      return;
    }
    setBusy("保存配置");
    try {
      const saved = await putPluginConfig(pluginId, values);
      setConfig(saved);
      toast(`配置已保存为 v${saved.config_version}`, "ok");
      setConfigVersions(await listPluginConfigVersions(pluginId));
    } catch (cause) {
      const text = `保存配置：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  async function activateConfigVersion(version: PluginConfigVersion) {
    if (busy) return;
    setBusy(`激活配置 v${version.config_version}`);
    try {
      const saved = await activatePluginConfigVersion(pluginId, version.config_version);
      setConfig(saved);
      setConfigVersions(await listPluginConfigVersions(pluginId));
      toast(`已激活配置 v${version.config_version}`, "ok");
    } catch (cause) {
      const text = `激活配置：${message(cause)}`;
      setError(text);
      toast(text, "error");
    } finally {
      setBusy(null);
    }
  }

  if (!canManage) {
    return (
      <section className="view active" data-panel="plugin-detail">
        <div className="page-head">
          <div>
            <h1>插件详情</h1>
            <p>版本、配置、运行时与任务进度。</p>
          </div>
        </div>
        <section className="panel">
          <div className="panel-body">
            <strong>仅管理员可访问</strong>
            <p className="ep-muted">当前账户没有管理员角色。插件管理为租户级操作，请让管理员访问。</p>
          </div>
        </section>
      </section>
    );
  }

  if (loading && !detail) {
    return (
      <section className="view active" data-panel="plugin-detail">
        <div className="detail-head">
          <button className="btn sm" type="button" onClick={() => goBack("plugins")}>返回</button>
          <div style={{ minWidth: 0 }}>
            <h1>读取插件…</h1>
            <p>{pluginId}</p>
          </div>
        </div>
        <section className="panel">
          <div className="panel-body ep-loading">加载中…</div>
        </section>
      </section>
    );
  }

  if (!detail) {
    return (
      <section className="view active" data-panel="plugin-detail">
        <div className="detail-head">
          <button className="btn sm" type="button" onClick={() => goBack("plugins")}>返回</button>
          <div style={{ minWidth: 0 }}>
            <h1>插件不可用</h1>
            <p>该插件可能已被删除或无权访问。</p>
          </div>
          <div className="actions">
            <button className="btn sm" type="button" onClick={() => void load()}>重试</button>
          </div>
        </div>
        {error && <div className="ep-error" role="alert">{error}</div>}
      </section>
    );
  }

  const chip = stateChip(detail.state);
  const manifest = detail.current_version?.manifest ?? {};
  const capabilities = manifest.capabilities ?? [];
  const activeRuntime = runtime?.instance ?? null;
  const runningJobs = jobs.filter((job) => !isTerminalJob(job));

  return (
    <section className="view active" data-panel="plugin-detail">
      <div className="detail-head">
        <button className="btn sm" type="button" onClick={() => goBack("plugins")}>
          <svg width={12} height={12} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2}>
            <path d="m15 6-6 6 6 6" />
          </svg>
          返回
        </button>
        <div style={{ minWidth: 0 }}>
          <h1>{detail.name}</h1>
          <p className="mono">{`${detail.key} · v${detail.version} · ${detail.id.slice(0, 8)}`}</p>
        </div>
        <div className="actions">
          <span className={`chip${chip.tone ? ` ${chip.tone}` : ""}`}>{chip.label}</span>
          {detail.enabled ? <span className="chip ok">启用</span> : <span className="chip">停用</span>}
          <span className="chip">{detail.runtime_kind || "none"}</span>
          <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void load()}>
            刷新
          </button>
          <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void toggleEnabled()}>
            {detail.enabled ? "停用" : "启用"}
          </button>
          <button className="btn sm primary" type="button" disabled={Boolean(busy)} onClick={() => void runInstall()}>
            安装
          </button>
          <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void runUninstall()}>
            卸载
          </button>
          <button className="btn sm danger" type="button" disabled={Boolean(busy)} onClick={() => void removePlugin()}>
            删除
          </button>
        </div>
      </div>

      {error && <div className="ep-error" role="alert">{error}</div>}
      {busy && <div className="ep-busy" role="status">正在处理：{busy}…</div>}

      <div className="detail-grid">
        <div className="detail-col">
          <section className="panel">
            <div className="panel-head">
              <h2>基本信息</h2>
              <span className="more">{detail.current_version ? `v${detail.current_version.version}` : "未安装版本"}</span>
            </div>
            <div className="panel-body">
              <dl className="kv two">
                <dt>Key</dt><dd className="mono">{detail.key}</dd>
                <dt>类型</dt><dd>{detail.kind}</dd>
                <dt>生命周期</dt><dd>{chip.label}</dd>
                <dt>运行时</dt><dd>{detail.runtime_kind || "none"}</dd>
                <dt>网络</dt><dd>{manifest.network || "none"}</dd>
                <dt>入口</dt><dd className="mono">{(manifest.entrypoint ?? []).join(" ") || "—"}</dd>
                <dt>创建</dt><dd>{fmtTime(detail.created_at)}</dd>
                <dt>更新</dt><dd>{fmtTime(detail.updated_at)}</dd>
              </dl>
              {detail.current_version && (
                <dl className="kv">
                  <dt>清单摘要</dt><dd className="mono">{detail.current_version.digest}</dd>
                  <dt>来源</dt><dd>{detail.current_version.source}</dd>
                </dl>
              )}
              <div style={{ marginTop: 8 }}>
                <strong>权限声明</strong>
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
                  {(detail.permissions ?? []).length > 0 ? (
                    (detail.permissions ?? []).map((permission) => (
                      <code key={permission}>{permission}</code>
                    ))
                  ) : (
                    <span className="ep-muted">未声明权限</span>
                  )}
                </div>
              </div>
              {(detail.hooks ?? []).length > 0 && (
                <div style={{ marginTop: 8 }}>
                  <strong>声明式 Hooks</strong>
                  <div className="admin-list">
                    {(detail.hooks ?? []).map((hook, index) => (
                      <div className="admin-row" key={`${hook.event}-${index}`}>
                        <div className="admin-row-main">
                          <div className="mono">{hook.event}</div>
                          <div className="ep-muted">
                            {hook.effect} · {hook.tool || "*"} {hook.message ? `· ${hook.message}` : ""}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>版本</h2>
              <div className="panel-actions">
                <span className="more">{versions.length} 个</span>
                <button
                  className="btn sm"
                  type="button"
                  disabled={Boolean(busy)}
                  onClick={() => setVersionFormOpen((value) => !value)}
                >
                  {versionFormOpen ? "取消" : "登记版本"}
                </button>
              </div>
            </div>
            <div className="panel-body">
              {versionFormOpen && (
                <form className="ep-form" onSubmit={registerVersion}>
                  <label className="ep-field">
                    <span>清单（ipx-plugin.json 内容）</span>
                    <textarea name="manifest" rows={8} spellCheck={false} placeholder='{"key": "my.plugin", "version": "1.0.0", …}' />
                  </label>
                  <div className="ep-form-actions">
                    <button className="btn primary" type="submit" disabled={Boolean(busy)}>登记</button>
                  </div>
                </form>
              )}
              {versions.length === 0 ? (
                <p className="ep-muted">尚未登记任何版本。</p>
              ) : (
                <div className="ep-table-wrap">
                  <table className="ep-table">
                    <thead>
                      <tr>
                        <th>版本</th>
                        <th>状态</th>
                        <th>摘要</th>
                        <th>来源</th>
                        <th>登记时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {versions.map((version) => {
                        const vChip = versionChip(version.status);
                        return (
                          <tr key={version.id}>
                            <td>v{version.version}</td>
                            <td>
                              <span className={`chip${vChip.tone ? ` ${vChip.tone}` : ""}`}>{vChip.label}</span>
                            </td>
                            <td className="mono">{version.digest.slice(0, 12)}…</td>
                            <td>{version.source}</td>
                            <td>{fmtTime(version.created_at)}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>配置</h2>
              <span className="more">
                {config?.config_version ? `当前 v${config.config_version}` : "未配置"}
              </span>
            </div>
            <div className="panel-body">
              <form className="ep-form" onSubmit={saveConfig}>
                <label className="ep-field">
                  <span>{`配置值（JSON；secret 用 ${SECRET_REF_HINT} 引用）`}</span>
                  <textarea
                    key={config?.config_version ?? "empty"}
                    name="values"
                    rows={7}
                    spellCheck={false}
                    defaultValue={JSON.stringify(config?.values ?? {}, null, 2)}
                  />
                </label>
                <div className="ep-form-actions">
                  <button className="btn primary" type="submit" disabled={Boolean(busy)}>保存配置</button>
                </div>
              </form>
              {(config?.missing_secrets?.length ?? 0) > 0 && (
                <div className="ep-error" role="alert">
                  缺失 secret：{config?.missing_secrets?.join("、")}（环境注入 {"<NAME>_FILE"} 后生效）
                </div>
              )}
              {configVersions.length > 0 && (
                <div className="admin-list" style={{ marginTop: 10 }}>
                  {configVersions.map((version) => (
                    <div className="admin-row" key={version.config_version}>
                      <div className="admin-row-main">
                        <div>v{version.config_version} · {fmtTime(version.created_at)}</div>
                        <div className="ep-muted">
                          {version.config_version === config?.config_version ? "激活中" : "历史版本"}
                          {version.created_by ? ` · ${version.created_by.slice(0, 8)}` : ""}
                        </div>
                      </div>
                      <div className="admin-row-actions">
                        {version.config_version !== config?.config_version && (
                          <button
                            className="btn small"
                            type="button"
                            disabled={Boolean(busy)}
                            onClick={() => void activateConfigVersion(version)}
                          >
                            激活
                          </button>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </div>

        <div className="detail-col">
          <section className="panel">
            <div className="panel-head">
              <h2>运行时</h2>
              <div className="panel-actions">
                <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void runRuntimeAction("start")}>
                  启动
                </button>
                <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void runRuntimeAction("stop")}>
                  停止
                </button>
                <button className="btn sm" type="button" disabled={Boolean(busy)} onClick={() => void runRuntimeAction("restart")}>
                  重启
                </button>
              </div>
            </div>
            <div className="panel-body">
              {activeRuntime ? (
                <dl className="kv two">
                  <dt>实例</dt><dd className="mono">{activeRuntime.id.slice(0, 8)}</dd>
                  <dt>形态</dt><dd>{activeRuntime.mode}</dd>
                  <dt>状态</dt>
                  <dd>
                    <span className={`chip${activeRuntime.state === "ready" ? " ok" : activeRuntime.state === "error" ? " danger" : ""}`}>
                      {activeRuntime.state}
                    </span>
                  </dd>
                  <dt>PID</dt><dd className="mono">{activeRuntime.pid ?? "—"}</dd>
                  <dt>重启次数</dt><dd>{activeRuntime.restarts}</dd>
                  <dt>最近健康</dt><dd>{fmtTime(activeRuntime.last_health_at)}</dd>
                  <dt>启动时间</dt><dd>{fmtTime(activeRuntime.started_at)}</dd>
                </dl>
              ) : (
                <p className="ep-muted">没有活动实例。点击「启动」由 worker 拉起插件进程。</p>
              )}
              {activeRuntime?.last_error && (
                <div className="ep-error" role="alert">{activeRuntime.last_error}</div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>任务</h2>
              <span className="more">
                {runningJobs.length > 0 ? `${runningJobs.length} 进行中` : `${jobs.length} 条`}
              </span>
            </div>
            <div className="panel-body">
              {jobs.length === 0 ? (
                <p className="ep-muted">暂无安装 / 运行时任务。</p>
              ) : (
                <div className="admin-list">
                  {jobs.map((job) => (
                    <div className="admin-row" key={job.id}>
                      <div className="admin-row-main">
                        <div>{job.action} · {job.status}</div>
                        <div className="ep-muted mono">
                          {job.id.slice(0, 8)} · 尝试 {job.attempts}/{job.max_attempts} · {fmtTime(job.created_at)}
                        </div>
                        {job.error && <div className="ep-error">{job.error}</div>}
                      </div>
                      <div className="admin-row-actions">
                        <span
                          className={`chip${
                            job.status === "succeeded"
                              ? " ok"
                              : job.status === "failed"
                                ? " danger"
                                : ""
                          }`}
                        >
                          {job.status}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>工具目录</h2>
              <div className="panel-actions">
                <span className="more">{capabilities.length} 个能力</span>
                <button className="btn sm primary" type="button" disabled={Boolean(busy)} onClick={() => void runToolsSync()}>
                  同步
                </button>
              </div>
            </div>
            <div className="panel-body">
              {capabilities.length === 0 ? (
                <p className="ep-muted">清单未声明能力。</p>
              ) : (
                <div className="ep-table-wrap">
                  <table className="ep-table">
                    <thead>
                      <tr>
                        <th>能力</th>
                        <th>说明</th>
                        <th>副作用</th>
                      </tr>
                    </thead>
                    <tbody>
                      {capabilities.map((capability) => (
                        <tr key={capability.id ?? capability.description}>
                          <td className="mono">{capability.id}</td>
                          <td>{capability.description || "—"}</td>
                          <td>
                            {capability.side_effects
                              ? <span className="chip warn">有</span>
                              : <span className="chip ok">无</span>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <p className="ep-muted" style={{ marginTop: 8 }}>
                同步会把能力写入工具目录（source=plugin），Agent 侧经既有绑定发现。
              </p>
            </div>
          </section>

          <section className="panel">
            <div className="panel-head">
              <h2>用量</h2>
              <div className="panel-actions">
                <a className="btn sm" href={routeHash("costs")}>成本中心</a>
                <a className="btn sm" href={routeHash("monitor")}>监控</a>
              </div>
            </div>
            <div className="panel-body">
              {usage ? (
                <>
                  <dl className="kv two">
                    <dt>调用</dt><dd>{usage.calls}</dd>
                    <dt>错误</dt><dd>{usage.errors}</dd>
                    <dt>p50</dt><dd>{usage.p50_ms} ms</dd>
                    <dt>p95</dt><dd>{usage.p95_ms} ms</dd>
                    <dt>成本</dt><dd>${usage.cost_usd.toFixed(4)}</dd>
                    <dt>窗口</dt><dd>近 30 天</dd>
                  </dl>
                  {usage.by_tool.length > 0 && (
                    <div className="ep-table-wrap" style={{ marginTop: 8 }}>
                      <table className="ep-table">
                        <thead>
                          <tr>
                            <th>工具</th>
                            <th>调用</th>
                            <th>错误</th>
                          </tr>
                        </thead>
                        <tbody>
                          {usage.by_tool.map((item) => (
                            <tr key={item.tool}>
                              <td className="mono">{item.tool}</td>
                              <td>{item.calls}</td>
                              <td>{item.errors}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  {usage.recent_traces.length > 0 && (
                    <div className="admin-list" style={{ marginTop: 8 }}>
                      {usage.recent_traces.map((trace) => (
                        <div className="admin-row" key={trace.trace_id}>
                          <div className="admin-row-main">
                            <div className="mono">{trace.tool}</div>
                            <div className="ep-muted mono">{trace.trace_id.slice(0, 16)}… · {fmtTime(trace.created_at)}</div>
                          </div>
                          <div className="admin-row-actions">
                            <span
                              className={`chip${trace.status === "succeeded" ? " ok" : trace.status === "failed" ? " danger" : ""}`}
                            >
                              {trace.status}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <p className="ep-muted">暂无用量数据（调用插件工具后这里会显示调用、延迟与 trace）。</p>
              )}
            </div>
          </section>
        </div>
      </div>
    </section>
  );
}
