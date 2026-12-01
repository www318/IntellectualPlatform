import { EXTENSION_GROUPS } from "../modes";
import { esc } from "../ui";

function moduleCard(view: string, name: string, desc: string, icon: string): string {
  return `<button class="more-card" type="button" data-nav="${esc(view)}">
    <span class="more-card-top">
      <span class="more-card-icon" aria-hidden="true">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round">${icon}</svg>
      </span>
      <span class="more-card-state"><i></i>可用</span>
    </span>
    <strong>${esc(name)}</strong>
    <span class="more-card-desc">${esc(desc)}</span>
    <span class="more-card-foot">打开模块</span>
  </button>`;
}

export function renderMore(): string {
  const total = EXTENSION_GROUPS.reduce((sum, group) => sum + group.items.length, 0);
  return `<div class="more-hero">
      <div class="more-hero-copy">
        <h1>扩展中心</h1>
        <p>侧边栏只保留日常入口，配置、编排、集成与观测集中在这里。共 ${total} 个模块，按组浏览，或直接用 ⌘K 搜索跳转。</p>
        <div class="more-hero-tags">
          <span class="chip brand">${total} 个模块</span>
          <span class="chip">⌘K 直达</span>
          <span class="chip">租户隔离</span>
        </div>
      </div>
    </div>

    ${EXTENSION_GROUPS.map(
      (group) => `<section class="more-group">
        <div class="more-section-head">
          <h2>${esc(group.label)}</h2>
          <span>${group.items.length} 个模块</span>
        </div>
        <div class="more-grid">
          ${group.items
            .map((item) => moduleCard(item.view, item.label, item.desc ?? "", item.icon))
            .join("")}
        </div>
      </section>`,
    ).join("")}

    <p class="table-foot">需要管理员权限；普通成员访问会收到 403。高风险操作会写入审计，不会越过审批。</p>`;
}
