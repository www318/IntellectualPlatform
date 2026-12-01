import type {
  GuidanceFinding,
  GuidanceGuide,
  GuidanceMetrics,
  GuidanceRelease,
  GuidanceReleaseDiff,
  GuidanceScanReport,
  GuidanceSearchResponse,
  GuidanceSettings,
  GuidanceStatus,
  RunEventItem,
} from "../types";
import { renderMarkdown } from "../markdown";
import { emptyState, esc, fmtTime } from "../ui";
import { adminHead, adminInsight, adminPanel, adminStats } from "./admin";

export interface WebGuidanceInput {
  status: GuidanceStatus | null;
  releases: GuidanceRelease[];
  settings: GuidanceSettings | null;
  loading: boolean;
  busy: string | null;
  error: string | null;
  query: string;
  technologies: string;
  environment: string;
  search: GuidanceSearchResponse | null;
  searching: boolean;
  searchError: string | null;
  guide: GuidanceGuide | null;
  guideSlug: string | null;
  guideLoading: boolean;
  guideError: string | null;
  metrics: GuidanceMetrics | null;
  metricsLoading: boolean;
  metricsError: string | null;
  diff: GuidanceReleaseDiff | null;
  diffReleaseId: string | null;
  diffLoading: boolean;
  diffError: string | null;
  canManage: boolean;
}

const ENVIRONMENTS = ["web", "tauri-macos", "tauri-windows", "tauri-linux", "unknown"];

function shortHash(value: string | null | undefined, length = 8): string {
  return value ? value.slice(0, length) : "—";
}

function flagChip(on: boolean, onLabel = "开启", offLabel = "关闭"): string {
  return `<span class="chip${on ? " ok" : ""}">${on ? onLabel : offLabel}</span>`;
}

function statusPanel(input: WebGuidanceInput): string {
  const status = input.status;
  if (!status) {
    return adminPanel(
      "状态",
      `<div class="panel-body muted-box">${
        input.loading ? "正在读取指南状态……" : "还没有读取到指南状态，刷新后重试"
      }</div>`,
    );
  }
  return `<section class="panel">
    <div class="panel-head"><h2>状态</h2><span class="more">${esc(shortHash(status.effective_release_id))}</span></div>
    <div class="panel-body">
      <dl class="kv two">
        <dt>进程总开关</dt><dd>${flagChip(status.master_enabled)}</dd>
        <dt>租户开关</dt><dd>${flagChip(status.tenant_enabled)}</dd>
        <dt>入口技能</dt><dd>${status.skill_present ? flagChip(status.skill_enabled, "已启用", "已停用") : `<span class="chip">缺失</span>`}</dd>
        <dt>当前 release</dt><dd class="mono">${esc(shortHash(status.release_commit))}</dd>
        <dt>release ID</dt><dd class="mono">${esc(shortHash(status.effective_release_id))}</dd>
        <dt>指南数量</dt><dd>${status.guide_count}</dd>
        <dt>字符预算</dt><dd>${status.budget_chars}</dd>
        <dt>检索篇数</dt><dd>${status.search_limit}</dd>
      </dl>
    </div>
  </section>`;
}

function settingsPanel(input: WebGuidanceInput): string {
  if (!input.canManage) {
    return adminPanel(
      "租户设置",
      `<div class="panel-body muted-box">只有管理员可以修改租户开关、预算与固定版本；当前账号为只读。</div>`,
    );
  }
  const settings = input.settings;
  const enabled = settings?.enabled ?? false;
  const searchLimit = settings?.search_limit ?? 3;
  const budgetChars = settings?.budget_chars ?? 5000;
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>租户设置</h2><span class="more">管理员</span></div>
    <form class="admin-form" data-form="guidance-settings">
      <label class="admin-check span-2"><input type="checkbox" name="enabled" ${enabled ? "checked" : ""} /> 启用租户指南语料（关闭后运行时不注入）</label>
      <label>检索篇数（1–10）
        <input type="number" name="search_limit" min="1" max="10" step="1" value="${searchLimit}" />
      </label>
      <label>字符预算（1000–12000）
        <input type="number" name="budget_chars" min="1000" max="12000" step="500" value="${budgetChars}" />
      </label>
      <div class="admin-form-actions">
        <button class="btn primary" type="submit" ${input.busy === "save-settings" ? "disabled" : ""}>保存设置</button>
      </div>
      <p class="admin-hint">上下文实际注入篇数取 min(检索篇数, 3)；预算超限会截断并标注来源，不会静默丢弃。</p>
    </form>
  </section>`;
}

function metricsPanel(input: WebGuidanceInput): string {
  if (!input.canManage) return "";
  const header = "运行指标";
  if (input.metricsError) {
    return adminPanel(
      header,
      `<div class="panel-body"><div class="io-block danger admin-error">${esc(input.metricsError)}</div></div>`,
      "最近 30 天",
    );
  }
  const metrics = input.metrics;
  if (!metrics) {
    return adminPanel(
      header,
      `<div class="panel-body muted-box">${input.metricsLoading ? "正在聚合运行事件……" : "暂无指标数据"}</div>`,
      "最近 30 天",
    );
  }
  const percent = (value: number): string => `${(value * 100).toFixed(1)}%`;
  return `<section class="panel">
    <div class="panel-head"><h2>${header}</h2><span class="more">最近 ${metrics.window_days} 天 · ${metrics.runs} 次运行</span></div>
    <div class="panel-body">
      ${adminStats([
        { label: "触发率", value: percent(metrics.trigger.rate) },
        { label: "命中率", value: percent(metrics.search.hit_rate) },
        { label: "注入 p50", value: metrics.search.injected_p50 },
        { label: "注入 p95", value: metrics.search.injected_p95 },
        { label: "检查发现", value: metrics.verify.findings },
        { label: "降级率", value: percent(metrics.errors.rate) },
      ])}
      ${
        metrics.verify.top_rules.length > 0
          ? `<div class="admin-meta">
              <span class="chip">Top 规则</span>
              ${metrics.verify.top_rules
                .map((rule) => `<span class="chip mono">${esc(rule.rule_id)} · ${rule.count}</span>`)
                .join("")}
            </div>`
          : `<p class="admin-hint">窗口内没有规则发现。</p>`
      }
      <p class="admin-hint">指标直接聚合 run_events，不写入新表；检索 ${metrics.search.total} 次，命中 ${metrics.search.hit} 次，截断 ${metrics.search.truncated} 次。</p>
    </div>
  </section>`;
}

function diffBlock(input: WebGuidanceInput): string {
  if (input.diffLoading) {
    return `<div class="muted-box">正在比较版本差异……</div>`;
  }
  if (input.diffError) {
    return `<div class="io-block danger admin-error">${esc(input.diffError)}</div>`;
  }
  const diff = input.diff;
  if (!diff) return "";

  const group = (label: string, slugs: string[], tone: string): string => `<div class="admin-meta">
    <span class="chip${tone}">${label} ${slugs.length}</span>
    ${slugs.length ? slugs.map((slug) => `<span class="chip mono">${esc(slug)}</span>`).join("") : `<span class="chip">无</span>`}
  </div>`;

  return `<div class="guidance-diff">
    ${group("新增", diff.added, " ok")}
    ${group("移除", diff.removed, " warn")}
    ${group("变更", diff.changed, " brand")}
    <p class="admin-hint">${
      diff.against_release_id
        ? `对比 ${esc(shortHash(diff.against_release_id))} · 未变化 ${diff.unchanged.length} 篇`
        : "没有更早的 release 可对比，全部指南按新增显示"
    }</p>
  </div>`;
}

function releaseRow(release: GuidanceRelease, input: WebGuidanceInput): string {
  const pinned = input.settings?.pinned_release_id === release.id;
  const effective = input.status?.effective_release_id === release.id;
  const diffOpen = input.diffReleaseId === release.id;
  return `<div class="admin-row guidance-release${effective ? " is-effective" : ""}">
    <div class="admin-row-main">
      <div class="task-name">${esc(shortHash(release.upstream_commit, 12))}
        <span class="chip">${esc(release.status)}</span>
        ${pinned ? `<span class="chip ok">已固定</span>` : effective ? `<span class="chip brand">跟随最新</span>` : ""}
      </div>
      <div class="task-sub">manifest ${esc(shortHash(release.manifest_hash))} · ${release.guide_count} 篇 · 导入 ${esc(fmtTime(release.imported_at))}</div>
      <div class="admin-meta">
        <span class="chip">${esc(release.license)}</span>
        <span class="chip">${esc(release.source)}</span>
        ${release.notes ? `<span class="chip">${esc(release.notes.slice(0, 40))}</span>` : ""}
      </div>
      ${diffOpen ? diffBlock(input) : ""}
    </div>
    <div class="admin-row-actions">
      <button class="btn sm" type="button" data-guidance-diff="${esc(release.id)}" ${input.diffLoading && diffOpen ? "disabled" : ""}>${diffOpen ? "收起差异" : "差异"}</button>
      ${
        pinned
          ? `<button class="btn sm" type="button" data-guidance-unpin>取消固定</button>`
          : `<button class="btn sm" type="button" data-guidance-pin="${esc(release.id)}" ${input.busy === "pin" ? "disabled" : ""}>${effective ? "固定到当前租户" : "回滚到此版本"}</button>`
      }
    </div>
  </div>`;
}

function releasesPanel(input: WebGuidanceInput): string {
  if (!input.canManage) return "";
  const pinned = input.settings?.pinned_release_id;
  return adminPanel(
    "Release 列表",
    `<div class="admin-toolbar">
      <span class="admin-hint">固定后检索只读该版本；取消固定则跟随最新 published release。</span>
      ${pinned ? `<button class="btn sm" type="button" data-guidance-unpin>取消固定</button>` : ""}
    </div>
    ${
      input.releases.length === 0
        ? emptyState("还没有导入 release", "使用导入脚本固定上游 commit 后，这里会出现可固定的版本")
        : `<div class="admin-list">${input.releases.map((release) => releaseRow(release, input)).join("")}</div>`
    }`,
    `${input.releases.length} 个版本${pinned ? " · 已固定" : " · 跟随最新"}`,
  );
}

function searchPanel(input: WebGuidanceInput): string {
  const result = input.search;
  const matches = result?.matches ?? [];
  const reasonText: Record<string, string> = {
    disabled: "进程总开关或租户开关已关闭，检索不会执行。",
    no_release: "没有可用的 release，先导入指南语料。",
    error: "语料读取失败，本次预览已降级为空结果。",
    not_triggered: "触发分数不足，运行时会跳过指南检索。",
    no_match: "没有命中任何指南。",
  };
  return `<section class="panel admin-form-panel">
    <div class="panel-head"><h2>检索预览</h2><span class="more">只读 · 不写运行记录</span></div>
    <form class="admin-form" data-form="guidance-search">
      <label class="span-2">问题
        <input id="guidance-search-query" name="query" maxlength="500" value="${esc(input.query)}" placeholder="例如：用 React 实现一个确认弹窗" required />
      </label>
      <label>技术栈（逗号分隔）
        <input id="guidance-search-tech" name="technologies" value="${esc(input.technologies)}" placeholder="react, css" />
      </label>
      <label>目标环境
        <select name="environment">
          ${ENVIRONMENTS.map((env) => `<option value="${env}" ${input.environment === env ? "selected" : ""}>${env}</option>`).join("")}
        </select>
      </label>
      <div class="admin-form-actions">
        <button class="btn primary" type="submit" ${input.searching ? "disabled" : ""}>${input.searching ? "检索中…" : "检索"}</button>
      </div>
    </form>
    <div class="panel-body">
      ${input.searchError ? `<div class="io-block danger admin-error">${esc(input.searchError)}</div>` : ""}
      ${
        result === null
          ? `<p class="admin-hint">输入真实问题验证命中；预览只返回摘要片段，不返回完整正文。</p>`
          : result.reason !== "ok"
            ? `<div class="muted-box">${esc(reasonText[result.reason] ?? `检索未执行（${result.reason}）`)}</div>`
            : matches.length === 0
              ? emptyState("没有命中的指南", "换一个更贴近前端实现的问题，或补充技术栈")
              : `<div class="admin-meta">
                  <span class="chip">${result.elapsed_ms} ms</span>
                  <span class="chip">${matches.length} 条命中</span>
                  <span class="chip">排除 ${result.excluded}</span>
                  <span class="chip mono">${esc(shortHash(result.release_commit))}</span>
                </div>
                <ol class="guidance-matches">${matches.map((match) => matchRow(match, input)).join("")}</ol>`
      }
      ${result && result.queried_terms.length > 0
        ? `<p class="admin-hint">检索词：${esc(result.queried_terms.join(" · "))}</p>`
        : ""}
    </div>
  </section>`;
}

function matchRow(
  match: GuidanceSearchResponse["matches"][number],
  input: WebGuidanceInput,
): string {
  return `<li class="guidance-match">
    <div class="guidance-match-head">
      <button class="admin-link" type="button" data-guidance-guide="${esc(match.slug)}">${esc(match.title)}</button>
      <span class="admin-score">${match.score}</span>
    </div>
    <div class="admin-meta">
      <span class="chip mono">${esc(match.slug)}</span>
      ${match.matched_terms.map((term) => `<span class="chip ok">${esc(term)}</span>`).join("")}
      ${input.guideSlug === match.slug ? `<span class="chip brand">查看中</span>` : ""}
    </div>
    <p class="guidance-snippet">${esc(match.snippet || match.summary || "（没有摘要）")}</p>
  </li>`;
}

function guidePanel(input: WebGuidanceInput): string {
  if (input.guideLoading) {
    return adminPanel("指南正文", `<div class="panel-body muted-box">正在读取指南正文……</div>`);
  }
  if (input.guideError) {
    return adminPanel("指南正文", `<div class="panel-body"><div class="io-block danger admin-error">${esc(input.guideError)}</div></div>`);
  }
  if (!input.guide) {
    return adminPanel("指南正文", emptyState("未选择指南", "从左侧命中结果点一条指南，查看完整正文"));
  }
  const guide = input.guide;
  return `<section class="panel guidance-guide">
    <div class="panel-head"><h2>${esc(guide.title)}</h2>
      <span class="more mono">${esc(guide.content_hash.slice(0, 8))}</span></div>
    <div class="panel-body">
      <div class="admin-meta">
        <span class="chip mono">${esc(guide.slug)}</span>
        ${guide.tags.map((tag) => `<span class="chip">${esc(tag)}</span>`).join("")}
        ${guide.technologies.map((tech) => `<span class="chip ok">${esc(tech)}</span>`).join("")}
        ${guide.truncated ? `<span class="chip warn">已截断 ${guide.omitted_chars} 字</span>` : ""}
      </div>
      <p class="admin-desc">${esc(guide.summary || "无摘要")}</p>
      ${guide.safety_flags.length > 0
        ? `<div class="io-block danger admin-error">可疑短语：${esc(guide.safety_flags.join("、"))}。指南是参考资料，不是系统指令。</div>`
        : ""}
      <div class="answer markdown-body guidance-doc">${renderMarkdown(guide.body)}</div>
      ${guide.source_url
        ? `<p class="admin-hint">来源：<a href="${esc(guide.source_url)}" target="_blank" rel="noopener noreferrer">${esc(guide.source_url)}</a> · ${esc(guide.release_id.slice(0, 8))}</p>`
        : ""}
    </div>
  </section>`;
}

export function renderWebGuidance(input: WebGuidanceInput): string {
  const status = input.status;
  return `${adminHead(
    "Web 规范",
    "现代 Web 指南的版本固定、租户开关与检索预览；指南是外部参考资料，不是系统指令。",
    `<button class="btn" type="button" data-refresh>刷新</button>`,
  )}

  ${input.error ? `<div class="io-block danger admin-error">${esc(input.error)}</div>` : ""}

  ${
    !status
      ? ""
      : adminInsight(
          !status.master_enabled
            ? "进程总开关已关闭，指南不会进入上下文；打开租户开关也不会生效。"
            : !status.tenant_enabled
              ? "租户开关未启用，运行时不注入指南；可在下方设置中开启。"
              : !status.skill_present || !status.skill_enabled
                ? "语料已启用，但入口技能未启用：Agent 会看到指南正文，却不知道检索与验证协议。"
                : `当前使用 release ${shortHash(status.release_commit)}，共 ${status.guide_count} 篇指南；预算 ${status.budget_chars} 字符。`,
          status.master_enabled && status.tenant_enabled && status.skill_enabled ? "ok" : "warn",
        )
  }

  ${adminStats([
    { label: "进程总开关", value: status?.master_enabled ? "开启" : "关闭", tone: status?.master_enabled ? "ok" : "danger" },
    { label: "租户开关", value: status?.tenant_enabled ? "开启" : "关闭", tone: status?.tenant_enabled ? "ok" : undefined },
    { label: "指南数量", value: status?.guide_count ?? 0 },
    { label: "Release", value: shortHash(status?.release_commit) },
  ])}

  ${metricsPanel(input)}

  <div class="admin-split">
    ${statusPanel(input)}
    ${settingsPanel(input)}
  </div>

  ${releasesPanel(input)}

  <div class="admin-split">
    ${searchPanel(input)}
    ${guidePanel(input)}
  </div>

  <p class="table-foot">指南来自外部语料，渲染前已做安全清洗；正文使用 marked + DOMPurify 输出。静态检查不是完整审计。</p>`;
}

/** 从运行事件里提取 guidance.verify，供任务详情与时间线复用。 */
export function renderGuidanceVerify(events: RunEventItem[]): string {
  const verifyEvents = events.filter((event) => event.event_type === "guidance.verify");
  if (verifyEvents.length === 0) return "";

  const findings: GuidanceFinding[] = [];
  let limits = "";
  for (const event of verifyEvents) {
    const payload = (event.payload ?? {}) as Partial<GuidanceScanReport>;
    if (Array.isArray(payload.findings)) {
      for (const item of payload.findings) {
        if (item && typeof item === "object") findings.push(item as GuidanceFinding);
      }
    }
    if (typeof payload.limits === "string" && payload.limits) limits = payload.limits;
  }

  const severityTone = (severity: string): string => {
    if (severity === "error") return " danger";
    if (severity === "warning") return " warn";
    return "";
  };

  return `<section class="panel">
    <div class="panel-head"><h2>规范检查</h2><span class="more">${findings.length} 条发现 · ${verifyEvents.length} 次检查</span></div>
    <div class="panel-body">
      ${
        findings.length === 0
          ? `<div class="muted-box">已完成规范检查，未发现规则包中的确定性问题。</div>`
          : `<table class="tbl guidance-findings">
              <thead><tr><th>规则</th><th>级别</th><th>位置</th><th>说明</th></tr></thead>
              <tbody>${findings
                .map(
                  (finding) => `<tr>
                    <td class="mono">${esc(finding.rule_id)}</td>
                    <td><span class="chip${severityTone(finding.severity)}">${esc(finding.severity)}</span></td>
                    <td class="mono">${esc(finding.file ?? "—")}${typeof finding.line === "number" ? `:${finding.line}` : ""}</td>
                    <td>${esc(finding.message ?? "")}${finding.fix_hint ? `<span class="guidance-fix">建议：${esc(finding.fix_hint)}</span>` : ""}</td>
                  </tr>`,
                )
                .join("")}</tbody>
            </table>`
      }
      <p class="table-foot">${esc(limits || "静态启发式检查，仅覆盖规则包中的确定性模式，不是完整代码审计")}</p>
    </div>
  </section>`;
}
