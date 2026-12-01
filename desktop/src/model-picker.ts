/**
 * AI 对话框的模型选择器。
 *
 * 交互与 TRAE 一致：顶部一个 Auto 开关（由 Agent / Harness 决定模型），
 * 下面是本租户登记的 Model Profile，选中后按该 Profile 调用模型。
 * 组件只负责渲染，选择结果由调用方写回状态。
 */
import type { ModelProfile } from "./types";
import { esc } from "./ui";

export interface ModelPickerInput {
  models: ModelProfile[];
  /** 选中的 Model Profile；空字符串表示尚未选择具体模型。 */
  selectedId: string;
  /** 自动选模：交给 Agent 绑定与 Harness 默认决定。 */
  auto: boolean;
  /** 弹层是否展开。 */
  open: boolean;
}

/** 用名称生成一个短标识，避免为每个供应商引入图片资源。 */
function initials(name: string): string {
  const trimmed = name.trim();
  if (!trimmed) return "?";
  const parts = trimmed.split(/[\s._\-/]+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return trimmed.slice(0, 2).toUpperCase();
}

function modelRow(profile: ModelProfile, selected: boolean): string {
  const state = selected ? " active" : "";
  const disabled = profile.enabled ? "" : " is-disabled";
  const action = profile.enabled ? `data-ws-model-option="${esc(profile.id)}"` : "disabled";
  const title = `${profile.name} · ${profile.model} · ${profile.provider_name ?? ""}`;
  return `<button class="ws-model-row${state}${disabled}" type="button" role="option" aria-selected="${selected}" ${action} title="${esc(title)}">
      <span class="ws-model-badge" aria-hidden="true">${esc(initials(profile.provider_name || profile.name))}</span>
      <span class="ws-model-row-name">${esc(profile.name)}</span>
      <span class="ws-model-row-meta" title="${esc(profile.model)}">${esc(profile.model)}</span>
    </button>`;
}

export function renderModelPicker(input: ModelPickerInput): string {
  const selected = input.models.find((profile) => profile.id === input.selectedId) ?? null;
  // The profile name is user-defined (often simply "default"); show the
  // actual model identifier in the compact trigger so the active model is clear.
  const label = input.auto || !selected ? "Auto" : selected.model;
  const rows = input.models.length > 0
    ? input.models.map((profile) => modelRow(profile, !input.auto && profile.id === input.selectedId)).join("")
    : `<div class="ws-model-empty">还没有登记模型，先在模型服务里添加。</div>`;

  return `<div class="ws-model-picker${input.open ? " is-open" : ""}">
      <button class="ws-model-trigger" type="button" data-ws-model-toggle aria-haspopup="listbox" aria-expanded="${input.open}" title="${esc(selected ? `${selected.name} · ${selected.model} · ${selected.provider_name ?? ""}` : "选择模型")}">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="M12 3.5 20 8v8l-8 4.5L4 16V8z"/><path d="M12 12v8.5M12 12l8-4M12 12 4 8"/></svg>
        <span class="ws-model-trigger-name">${esc(label)}</span>
        <svg class="ws-model-chev" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
      </button>
      <div class="ws-model-menu" role="listbox" aria-label="模型列表">
        <div class="ws-model-menu-head">
          <span class="ws-model-menu-title">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="4" y="7" width="16" height="12" rx="3"/><path d="M12 4v3M9 12h.01M15 12h.01"/></svg>
            Auto
          </span>
          <button class="ws-switch${input.auto ? " on" : ""}" type="button" role="switch" aria-checked="${input.auto}" data-ws-model-auto title="由 Agent 绑定与 Harness 默认决定模型">
            <span class="ws-switch-knob"></span>
          </button>
        </div>
        <div class="ws-model-menu-list">${rows}</div>
        <div class="ws-model-menu-foot">
          <button class="ws-model-manage" type="button" data-ws-model-manage>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="12" cy="12" r="3.2"/><path d="M12 3.5v2M12 18.5v2M20.5 12h-2M5.5 12h-2M18 6l-1.4 1.4M7.4 16.6 6 18M18 18l-1.4-1.4M7.4 7.4 6 6"/></svg>
            <span>添加模型</span>
          </button>
        </div>
      </div>
    </div>`;
}
