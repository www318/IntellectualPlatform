import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";

import type {
  GuidanceGuide,
  GuidanceMetrics,
  GuidanceRelease,
  GuidanceReleaseDiff,
  GuidanceSearchResponse,
  GuidanceSettings,
  GuidanceStatus,
} from "../../types";
import { fmtTime, toast } from "../../ui";
import { client } from "../api";
import { useAuth } from "../auth";
import { goBack } from "../router";
import { Button, EmptyState, ErrorState, Input, LoadingState, PageHead, Select } from "../ui";

const ENVIRONMENTS = ["web", "tauri-macos", "tauri-windows", "tauri-linux", "unknown"];

const REASON_TEXT: Record<string, string> = {
  disabled: "进程总开关或租户开关已关闭，检索不会执行。",
  no_release: "没有可用的 release，先导入指南语料。",
  error: "语料读取失败，本次预览已降级为空结果。",
  not_triggered: "触发分数不足，运行时会跳过指南检索。",
  no_match: "没有命中任何指南。",
};

const SPARK = (
  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
    <path d="M11 3.5l1.7 4.6 4.6 1.7-4.6 1.7L11 16.1 9.3 11.5 4.7 9.8l4.6-1.7z" />
    <path d="M18.4 15.2l.7 1.9 1.9.7-1.9.7-.7 1.9-.7-1.9-1.9-.7 1.9-.7z" />
  </svg>
);

function messageOf(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function shortHash(value: string | null | undefined, length = 8): string {
  return value ? value.slice(0, length) : "—";
}

function FlagChip({ on, onLabel = "开启", offLabel = "关闭" }: { on: boolean; onLabel?: string; offLabel?: string }) {
  return <span className={`chip${on ? " ok" : ""}`}>{on ? onLabel : offLabel}</span>;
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
          <strong style={cell.tone ? { color: `var(--ipx-${cell.tone})` } : undefined}>{cell.value}</strong>
        </div>
      ))}
    </div>
  );
}

/**
 * 租户指南语料（web-guidance）。
 *
 * 四个只读面（状态 / 发布 / 指标 / 差异）+ 两个表单（设置、检索）。
 * 固定 release 与取消固定都走 `PATCH /guidance/settings`，与经典实现一致。
 */
export function GuidancePage() {
  const { user } = useAuth();
  const [status, setStatus] = useState<GuidanceStatus | null>(null);
  const [releases, setReleases] = useState<GuidanceRelease[]>([]);
  const [settings, setSettings] = useState<GuidanceSettings | null>(null);
  const [metrics, setMetrics] = useState<GuidanceMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [metricsLoading, setMetricsLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [query, setQuery] = useState("");
  const [technologies, setTechnologies] = useState("");
  const [environment, setEnvironment] = useState("web");
  const [search, setSearch] = useState<GuidanceSearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [lastSearch, setLastSearch] = useState<{
    query: string;
    technologies: string[];
    environment: string;
  } | null>(null);

  const [guide, setGuide] = useState<GuidanceGuide | null>(null);
  const [guideSlug, setGuideSlug] = useState<string | null>(null);
  const [guideLoading, setGuideLoading] = useState(false);
  const [guideError, setGuideError] = useState<string | null>(null);

  const [metricsError, setMetricsError] = useState<string | null>(null);
  const [diff, setDiff] = useState<GuidanceReleaseDiff | null>(null);
  const [diffReleaseId, setDiffReleaseId] = useState<string | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState<string | null>(null);

  const canManage = (user?.roles ?? []).includes("admin");

  const load = useCallback(async (alive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const [statusPayload, releasePayload, settingsPayload] = await Promise.all([
        client.request<GuidanceStatus>("/guidance/status"),
        client.request<{ releases: GuidanceRelease[] }>("/guidance/releases"),
        client.request<GuidanceSettings>("/guidance/settings"),
      ]);
      if (!alive()) return;
      setStatus(statusPayload);
      setReleases(releasePayload.releases ?? []);
      setSettings(settingsPayload);
      setError(null);
    } catch (cause) {
      if (alive()) setError(messageOf(cause));
    } finally {
      if (alive()) setLoading(false);
    }
  }, []);

  const loadMetrics = useCallback(async (alive: () => boolean = () => true) => {
    setMetricsLoading(true);
    try {
      const payload = await client.request<GuidanceMetrics>("/guidance/metrics?window_days=30");
      if (alive()) {
        setMetrics(payload);
        setMetricsError(null);
      }
    } catch (cause) {
      if (alive()) setMetricsError(messageOf(cause));
    } finally {
      if (alive()) setMetricsLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    void load(() => live);
    void loadMetrics(() => live);
    return () => {
      live = false;
    };
  }, [load, loadMetrics]);

  async function pinRelease(releaseId: string | null) {
    if (busy) return;
    setBusy("pin");
    try {
      const next = await client.request<GuidanceSettings>("/guidance/settings", {
        method: "PATCH",
        body: { pinned_release_id: releaseId },
      });
      setSettings(next);
      toast(releaseId ? "已固定该 release" : "已恢复跟随最新 release", "ok");
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function openGuide(slug: string) {
    setGuideSlug(slug);
    setGuideLoading(true);
    setGuideError(null);
    try {
      const payload = await client.request<GuidanceGuide>(
        `/guidance/guides/${encodeURIComponent(slug)}?max_chars=12000`,
      );
      setGuide(payload);
    } catch (cause) {
      setGuide(null);
      setGuideError(messageOf(cause));
    } finally {
      setGuideLoading(false);
    }
  }

  async function openDiff(releaseId: string) {
    setDiffReleaseId(releaseId);
    setDiffLoading(true);
    setDiffError(null);
    try {
      const payload = await client.request<GuidanceReleaseDiff>(
        `/guidance/releases/${encodeURIComponent(releaseId)}/diff`,
      );
      setDiff(payload);
    } catch (cause) {
      setDiff(null);
      setDiffError(messageOf(cause));
    } finally {
      setDiffLoading(false);
    }
  }

  async function saveSettings(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy("settings");
    try {
      const next = await client.request<GuidanceSettings>("/guidance/settings", {
        method: "PATCH",
        body: {
          enabled: data.get("enabled") === "on",
          search_limit: Number(data.get("search_limit") ?? 5) || 5,
          budget_chars: Number(data.get("budget_chars") ?? 6000) || 6000,
        },
      });
      setSettings(next);
      toast("指南设置已保存", "ok");
      await load();
    } catch (cause) {
      toast(messageOf(cause), "error");
    } finally {
      setBusy(null);
    }
  }

  async function performSearch(params: { query: string; technologies: string[]; environment: string }) {
    setSearching(true);
    setSearchError(null);
    try {
      const payload = await client.request<GuidanceSearchResponse>("/guidance/search", {
        method: "POST",
        body: { ...params, limit: 8 },
      });
      setSearch(payload);
    } catch (cause) {
      setSearch(null);
      setSearchError(messageOf(cause));
    } finally {
      setSearching(false);
    }
  }

  async function runSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const text = (key: string) => String(data.get(key) ?? "").trim();
    const q = text("query");
    if (!q) {
      toast("先填写要检索的问题", "warn");
      return;
    }
    const techs = text("technologies")
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    const environmentText = text("environment") || "web";
    setQuery(q);
    setTechnologies(text("technologies"));
    setEnvironment(environmentText);
    const params = { query: q, technologies: techs, environment: environmentText };
    setLastSearch(params);
    await performSearch(params);
  }

  function statusPanel() {
    if (!status) {
      return (
        <Panel title="状态">
          <div className="panel-body">
            {loading ? (
              <LoadingState label="正在读取指南状态" />
            ) : (
              <EmptyState
                title="没有读到指南状态"
                description="确认租户已启用指南语料，然后点击页面右上角「刷新」重试。"
              />
            )}
          </div>
        </Panel>
      );
    }
    return (
      <section className="panel">
        <div className="panel-head"><h2>状态</h2><span className="more">{shortHash(status.effective_release_id)}</span></div>
        <div className="panel-body">
          <dl className="kv two">
            <dt>进程总开关</dt><dd><FlagChip on={status.master_enabled} /></dd>
            <dt>租户开关</dt><dd><FlagChip on={status.tenant_enabled} /></dd>
            <dt>入口技能</dt>
            <dd>
              {status.skill_present
                ? <FlagChip on={status.skill_enabled} onLabel="已启用" offLabel="已停用" />
                : <span className="chip">缺失</span>}
            </dd>
            <dt>当前 release</dt><dd className="mono">{shortHash(status.release_commit)}</dd>
            <dt>release ID</dt><dd className="mono">{shortHash(status.effective_release_id)}</dd>
            <dt>指南数量</dt><dd>{status.guide_count}</dd>
            <dt>字符预算</dt><dd>{status.budget_chars}</dd>
            <dt>检索篇数</dt><dd>{status.search_limit}</dd>
          </dl>
        </div>
      </section>
    );
  }

  function settingsPanel() {
    if (!canManage) {
      return (
        <Panel title="租户设置">
          <div className="panel-body muted-box">只有管理员可以修改租户开关、预算与固定版本；当前账号为只读。</div>
        </Panel>
      );
    }
    const enabled = settings?.enabled ?? false;
    const searchLimit = settings?.search_limit ?? 3;
    const budgetChars = settings?.budget_chars ?? 5000;
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head"><h2>租户设置</h2><span className="more">管理员</span></div>
        <form
          key={`${enabled}-${searchLimit}-${budgetChars}`}
          className="admin-form"
          onSubmit={(event) => void saveSettings(event)}
        >
          <label className="admin-check span-2">
            <input type="checkbox" name="enabled" defaultChecked={enabled} /> 启用租户指南语料（关闭后运行时不注入）
          </label>
          <Input
            label="检索篇数（1–10）"
            type="number"
            name="search_limit"
            min={1}
            max={10}
            step={1}
            defaultValue={searchLimit}
          />
          <Input
            label="字符预算（1000–12000）"
            type="number"
            name="budget_chars"
            min={1000}
            max={12000}
            step={500}
            defaultValue={budgetChars}
          />
          <div className="admin-form-actions">
            <Button
              variant="primary"
              type="submit"
              loading={busy === "settings"}
              disabled={Boolean(busy)}
            >
              保存设置
            </Button>
          </div>
          <p className="admin-hint">上下文实际注入篇数取 min(检索篇数, 3)；预算超限会截断并标注来源，不会静默丢弃。</p>
        </form>
      </section>
    );
  }

  function metricsPanel() {
    if (!canManage) return null;
    const header = "运行指标";
    if (metricsError) {
      return (
        <Panel title={header} more="最近 30 天">
          <div className="panel-body">
            <ErrorState message={metricsError} retry={() => void loadMetrics()} />
          </div>
        </Panel>
      );
    }
    if (!metrics) {
      return (
        <Panel title={header} more="最近 30 天">
          <div className="panel-body">
            {metricsLoading ? (
              <LoadingState label="正在聚合运行事件" rows={2} />
            ) : (
              <EmptyState
                title="窗口内没有指标"
                description="最近 30 天还没有指南触发或注入的 run_events；先发起一次带指南检索的运行。"
              />
            )}
          </div>
        </Panel>
      );
    }
    const percent = (value: number): string => `${(value * 100).toFixed(1)}%`;
    return (
      <section className="panel">
        <div className="panel-head">
          <h2>{header}</h2>
          <span className="more">最近 {metrics.window_days} 天 · {metrics.runs} 次运行</span>
        </div>
        <div className="panel-body">
          <Stats cells={[
            { label: "触发率", value: percent(metrics.trigger.rate) },
            { label: "命中率", value: percent(metrics.search.hit_rate) },
            { label: "注入 p50", value: metrics.search.injected_p50 },
            { label: "注入 p95", value: metrics.search.injected_p95 },
            { label: "检查发现", value: metrics.verify.findings },
            { label: "降级率", value: percent(metrics.errors.rate) },
          ]} />
          {metrics.verify.top_rules.length > 0 ? (
            <div className="admin-meta">
              <span className="chip">Top 规则</span>
              {metrics.verify.top_rules.map((rule) => (
                <span key={rule.rule_id} className="chip mono">{rule.rule_id} · {rule.count}</span>
              ))}
            </div>
          ) : (
            <p className="admin-hint">窗口内没有规则发现。</p>
          )}
          <p className="admin-hint">指标直接聚合 run_events，不写入新表；检索 {metrics.search.total} 次，命中 {metrics.search.hit} 次，截断 {metrics.search.truncated} 次。</p>
        </div>
      </section>
    );
  }

  function diffBlock() {
    if (diffLoading) {
      return <LoadingState label="正在比较版本差异" />;
    }
    if (diffError) {
      return (
        <ErrorState
          message={diffError}
          retry={diffReleaseId ? () => void openDiff(diffReleaseId) : undefined}
        />
      );
    }
    if (!diff) return null;

    const group = (label: string, slugs: string[], tone: string) => (
      <div className="admin-meta">
        <span className={`chip${tone}`}>{label} {slugs.length}</span>
        {slugs.length
          ? slugs.map((slug) => <span key={slug} className="chip mono">{slug}</span>)
          : <span className="chip">无</span>}
      </div>
    );

    return (
      <div className="guidance-diff">
        {group("新增", diff.added, " ok")}
        {group("移除", diff.removed, " warn")}
        {group("变更", diff.changed, " brand")}
        <p className="admin-hint">
          {diff.against_release_id
            ? `对比 ${shortHash(diff.against_release_id)} · 未变化 ${diff.unchanged.length} 篇`
            : "没有更早的 release 可对比，全部指南按新增显示"}
        </p>
      </div>
    );
  }

  function releaseRow(release: GuidanceRelease) {
    const pinned = settings?.pinned_release_id === release.id;
    const effective = status?.effective_release_id === release.id;
    const diffOpen = diffReleaseId === release.id;
    return (
      <div key={release.id} className={`admin-row guidance-release${effective ? " is-effective" : ""}`}>
        <div className="admin-row-main">
          <div className="task-name">
            {shortHash(release.upstream_commit, 12)}
            {" "}
            <span className="chip">{release.status}</span>
            {" "}
            {pinned
              ? <span className="chip ok">已固定</span>
              : effective
                ? <span className="chip brand">跟随最新</span>
                : null}
          </div>
          <div className="task-sub">manifest {shortHash(release.manifest_hash)} · {release.guide_count} 篇 · 导入 {fmtTime(release.imported_at)}</div>
          <div className="admin-meta">
            <span className="chip">{release.license}</span>
            <span className="chip">{release.source}</span>
            {release.notes ? <span className="chip">{release.notes.slice(0, 40)}</span> : null}
          </div>
          {diffOpen ? diffBlock() : null}
        </div>
        <div className="admin-row-actions">
          <Button
            size="sm"
            disabled={diffLoading && diffOpen}
            onClick={() => void openDiff(release.id)}
          >
            {diffOpen ? "收起差异" : "差异"}
          </Button>
          {pinned ? (
            <Button size="sm" onClick={() => void pinRelease(null)}>取消固定</Button>
          ) : (
            <Button
              size="sm"
              disabled={busy === "pin"}
              onClick={() => void pinRelease(release.id)}
            >
              {effective ? "固定到当前租户" : "回滚到此版本"}
            </Button>
          )}
        </div>
      </div>
    );
  }

  function releasesPanel() {
    if (!canManage) return null;
    const pinned = settings?.pinned_release_id;
    return (
      <Panel
        title="Release 列表"
        more={`${releases.length} 个版本${pinned ? " · 已固定" : " · 跟随最新"}`}
      >
        <div className="admin-toolbar">
          <span className="admin-hint">固定后检索只读该版本；取消固定则跟随最新 published release。</span>
          {pinned ? <Button size="sm" onClick={() => void pinRelease(null)}>取消固定</Button> : null}
        </div>
        {releases.length === 0 ? (
          <EmptyState title="还没有导入 release" description="使用导入脚本固定上游 commit 后，这里会出现可固定的版本" />
        ) : (
          <div className="admin-list">
            {releases.map((release) => releaseRow(release))}
          </div>
        )}
      </Panel>
    );
  }

  function matchRow(match: GuidanceSearchResponse["matches"][number], index: number) {
    return (
      <li key={`${match.slug}-${index}`} className="guidance-match">
        <div className="guidance-match-head">
          <button className="admin-link" type="button" onClick={() => void openGuide(match.slug)}>{match.title}</button>
          <span className="admin-score">{match.score}</span>
        </div>
        <div className="admin-meta">
          <span className="chip mono">{match.slug}</span>
          {match.matched_terms.map((term) => <span key={term} className="chip ok">{term}</span>)}
          {guideSlug === match.slug ? <span className="chip brand">查看中</span> : null}
        </div>
        <p className="guidance-snippet">{match.snippet || match.summary || "（没有摘要）"}</p>
      </li>
    );
  }

  function searchPanel() {
    const result = search;
    const matches = result?.matches ?? [];
    return (
      <section className="panel admin-form-panel">
        <div className="panel-head"><h2>检索预览</h2><span className="more">只读 · 不写运行记录</span></div>
        <form className="admin-form" onSubmit={(event) => void runSearch(event)}>
          <div className="span-2">
            <Input
              label="问题"
              id="guidance-search-query"
              name="query"
              maxLength={500}
              defaultValue={query}
              placeholder="例如：用 React 实现一个确认弹窗"
              required
            />
          </div>
          <Input
            label="技术栈（逗号分隔）"
            id="guidance-search-tech"
            name="technologies"
            defaultValue={technologies}
            placeholder="react, css"
          />
          <Select
            label="目标环境"
            name="environment"
            defaultValue={environment}
            options={ENVIRONMENTS.map((env) => ({ value: env, label: env }))}
          />
          <div className="admin-form-actions">
            <Button variant="primary" type="submit" loading={searching} disabled={searching}>检索</Button>
          </div>
        </form>
        <div className="panel-body">
          {searchError ? (
            <ErrorState
              message={searchError}
              retry={lastSearch ? () => void performSearch(lastSearch) : undefined}
            />
          ) : null}
          {result === null ? (
            <p className="admin-hint">输入真实问题验证命中；预览只返回摘要片段，不返回完整正文。</p>
          ) : result.reason !== "ok" ? (
            <div className="muted-box">{REASON_TEXT[result.reason] ?? `检索未执行（${result.reason}）`}</div>
          ) : matches.length === 0 ? (
            <EmptyState title="没有命中的指南" description="换一个更贴近前端实现的问题，或补充技术栈" />
          ) : (
            <>
              <div className="admin-meta">
                <span className="chip">{result.elapsed_ms} ms</span>
                <span className="chip">{matches.length} 条命中</span>
                <span className="chip">排除 {result.excluded}</span>
                <span className="chip mono">{shortHash(result.release_commit)}</span>
              </div>
              <ol className="guidance-matches">
                {matches.map((match, index) => matchRow(match, index))}
              </ol>
            </>
          )}
          {result && result.queried_terms.length > 0 ? (
            <p className="admin-hint">检索词：{result.queried_terms.join(" · ")}</p>
          ) : null}
        </div>
      </section>
    );
  }

  function guidePanel() {
    if (guideLoading) {
      return (
        <Panel title="指南正文">
          <div className="panel-body"><LoadingState label="正在读取指南正文" rows={4} /></div>
        </Panel>
      );
    }
    if (guideError) {
      return (
        <Panel title="指南正文">
          <div className="panel-body">
            <ErrorState
              message={guideError}
              retry={guideSlug ? () => void openGuide(guideSlug) : undefined}
            />
          </div>
        </Panel>
      );
    }
    if (!guide) {
      return (
        <Panel title="指南正文">
          <div className="panel-body">
            <EmptyState title="未选择指南" description="从左侧命中结果点一条指南，查看完整正文" />
          </div>
        </Panel>
      );
    }
    return (
      <section className="panel guidance-guide">
        <div className="panel-head">
          <h2>{guide.title}</h2>
          <span className="more mono">{guide.content_hash.slice(0, 8)}</span>
        </div>
        <div className="panel-body">
          <div className="admin-meta">
            <span className="chip mono">{guide.slug}</span>
            {guide.tags.map((tag) => <span key={tag} className="chip">{tag}</span>)}
            {guide.technologies.map((tech) => <span key={tech} className="chip ok">{tech}</span>)}
            {guide.truncated ? <span className="chip warn">已截断 {guide.omitted_chars} 字</span> : null}
          </div>
          <p className="admin-desc">{guide.summary || "无摘要"}</p>
          {guide.safety_flags.length > 0 ? (
            <div className="io-block danger admin-error">可疑短语：{guide.safety_flags.join("、")}。指南是参考资料，不是系统指令。</div>
          ) : null}
          <div className="answer markdown-body guidance-doc">
            {guide.body.split(/\n{2,}/).filter(Boolean).map((block, index) => (
              <p key={index}>{block}</p>
            ))}
          </div>
          {guide.source_url ? (
            <p className="admin-hint">
              来源：<a href={guide.source_url} target="_blank" rel="noopener noreferrer">{guide.source_url}</a>
              {" · "}{guide.release_id.slice(0, 8)}
            </p>
          ) : null}
        </div>
      </section>
    );
  }

  return (
    <section className="view active" data-panel="web-guidance">
      <PageHead
        title="Web 规范"
        description="现代 Web 指南的版本固定、租户开关与检索预览；指南是外部参考资料，不是系统指令。"
        meta={<span className="admin-scope"><i />租户级</span>}
        actions={<>
          <Button variant="ghost" onClick={() => goBack("more")}>← 返回</Button>
          <Button onClick={() => { void load(); void loadMetrics(); }}>刷新</Button>
        </>}
      />

      {error ? (
        <ErrorState
          message={error}
          retry={() => {
            void load();
            void loadMetrics();
          }}
        />
      ) : null}

      {!status ? null : (
        <Insight
          text={
            !status.master_enabled
              ? "进程总开关已关闭，指南不会进入上下文；打开租户开关也不会生效。"
              : !status.tenant_enabled
                ? "租户开关未启用，运行时不注入指南；可在下方设置中开启。"
                : !status.skill_present || !status.skill_enabled
                  ? "语料已启用，但入口技能未启用：Agent 会看到指南正文，却不知道检索与验证协议。"
                  : `当前使用 release ${shortHash(status.release_commit)}，共 ${status.guide_count} 篇指南；预算 ${status.budget_chars} 字符。`
          }
          tone={status.master_enabled && status.tenant_enabled && status.skill_enabled ? "ok" : "warn"}
        />
      )}

      <Stats cells={[
        { label: "进程总开关", value: status?.master_enabled ? "开启" : "关闭", tone: status?.master_enabled ? "ok" : "danger" },
        { label: "租户开关", value: status?.tenant_enabled ? "开启" : "关闭", tone: status?.tenant_enabled ? "ok" : undefined },
        { label: "指南数量", value: status?.guide_count ?? 0 },
        { label: "Release", value: shortHash(status?.release_commit) },
      ]} />

      {metricsPanel()}

      <div className="admin-split">
        {statusPanel()}
        {settingsPanel()}
      </div>

      {releasesPanel()}

      <div className="admin-split">
        {searchPanel()}
        {guidePanel()}
      </div>

      <p className="table-foot">指南来自外部语料，渲染前已做安全清洗；正文使用 marked + DOMPurify 输出。静态检查不是完整审计。</p>
    </section>
  );
}
