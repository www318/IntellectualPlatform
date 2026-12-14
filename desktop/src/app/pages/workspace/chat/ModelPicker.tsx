import { useEffect, useRef } from "react";

import type { ModelProfile } from "../../../../types";
import { initials } from "./text";
import { modelPickerLabel } from "../chat-panel-utils";

export function ModelPicker({
  models,
  selectedId,
  auto,
  open,
  onToggle,
  onSelect,
  onAuto,
  onManage,
  loading = false,
}: {
  models: ModelProfile[];
  selectedId: string;
  auto: boolean;
  open: boolean;
  onToggle: () => void;
  onSelect: (id: string) => void;
  onAuto: () => void;
  onManage: () => void;
  loading?: boolean;
}) {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const selected = models.find((profile) => profile.id === selectedId) ?? null;
  const label = !auto && loading ? "加载中…" : modelPickerLabel(auto, selectedId, models);
  const invalid = !auto && !loading && label !== "Auto" && label !== (selected?.model ?? "");
  const triggerTitle = selected
    ? `${selected.name} · ${selected.model} · ${selected.provider_name}${selected.enabled ? "" : "（已停用）"}`
    : invalid
      ? label
      : "选择模型";

  useEffect(() => {
    if (!open) return;
    const close = (event: PointerEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) onToggle();
    };
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [open, onToggle]);

  return (
    <div className={`ws-model-picker${open ? " is-open" : ""}`} ref={boxRef}>
      <button
        className={`ws-model-trigger${invalid ? " is-invalid" : ""}`}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        title={triggerTitle}
        onClick={onToggle}
      >
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
          <path d="M12 3.5 20 8v8l-8 4.5L4 16V8z" />
          <path d="M12 12v8.5M12 12l8-4M12 12 4 8" />
        </svg>
        <span className="ws-model-trigger-name">{label}</span>
        <svg className="ws-model-chev" width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      <div className="ws-model-menu" role="listbox" aria-label="模型列表">
        <div className="ws-model-menu-head">
          <span className="ws-model-menu-title">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
              <rect x="4" y="7" width="16" height="12" rx="3" />
              <path d="M12 4v3M9 12h.01M15 12h.01" />
            </svg>
            Auto
          </span>
          <button
            className={`ws-switch${auto ? " on" : ""}`}
            type="button"
            role="switch"
            aria-checked={auto}
            title="由 Agent 绑定与 Harness 默认决定模型"
            onClick={onAuto}
          >
            <span className="ws-switch-knob" />
          </button>
        </div>
        <div className="ws-model-menu-list">
          {models.length === 0 ? (
            <div className="ws-model-empty">还没有登记模型，先在模型服务里添加。</div>
          ) : (
            models.map((profile) => (
              <button
                className={`ws-model-row${!auto && profile.id === selectedId ? " active" : ""}${profile.enabled ? "" : " is-disabled"}`}
                type="button"
                role="option"
                aria-selected={!auto && profile.id === selectedId}
                key={profile.id}
                disabled={!profile.enabled}
                title={`${profile.name} · ${profile.model} · ${profile.provider_name}`}
                onClick={() => onSelect(profile.id)}
              >
                <span className="ws-model-badge" aria-hidden="true">
                  {initials(profile.provider_name || profile.name)}
                </span>
                <span className="ws-model-row-name">{profile.name}</span>
                <span className="ws-model-row-meta" title={profile.model}>
                  {profile.model}
                </span>
              </button>
            ))
          )}
        </div>
        <div className="ws-model-menu-foot">
          <button className="ws-model-manage" type="button" onClick={onManage}>
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
              <circle cx="12" cy="12" r="3.2" />
              <path d="M12 3.5v2M12 18.5v2M20.5 12h-2M5.5 12h-2M18 6l-1.4 1.4M7.4 16.6 6 18M18 18l-1.4-1.4M7.4 7.4 6 6" />
            </svg>
            <span>添加模型</span>
          </button>
        </div>
      </div>
    </div>
  );
}
