export interface InspectorPanelProps {
  onClose(): void;
  onReset(): void;
  onResetWidth(): void;
}

/**
 * 右侧 Inspector：只承载布局与快捷键。
 *
 * 曾经这里还列出「工作区 / 当前对象 / 打开的标签 / 本工作区页面」，这四块内容
 * 与顶部标签栏、页面标题和 ⌘K 命令面板完全重复（UI-02 起删除），避免同一信息
 * 在界面上出现三次。选中对象的详情留给页面自己：当前架构没有跨页面的 selection
 * 通道，强行接入等于再造一套状态。
 */
export function InspectorPanel({ onClose, onReset, onResetWidth }: InspectorPanelProps) {
  return (
    <aside className="inspector" id="inspector" aria-label="Inspector">
      <div className="insp-head">
        <h2>Inspector</h2>
        <button
          className="icon-btn"
          type="button"
          title="隐藏 Inspector"
          aria-label="隐藏 Inspector"
          onClick={onClose}
        >
          ×
        </button>
      </div>

      <div className="insp-body">
        <section className="insp-section">
          <h3>布局</h3>
          <p className="insp-note">标签、Inspector 显隐与宽度会保存在当前账号下。</p>
          <button className="layout-menu-item" type="button" onClick={onReset}>
            <span>重置布局</span>
            <small>仅保留当前页</small>
          </button>
          <button className="layout-menu-item" type="button" onClick={onResetWidth}>
            <span>恢复默认宽度</span>
            <small>320px</small>
          </button>
        </section>

        <section className="insp-section">
          <h3>快捷键</h3>
          <ul className="insp-shortcuts">
            <li>
              <kbd>⌘K</kbd>
              <span>命令面板</span>
            </li>
          </ul>
          <p className="insp-note">标签、布局预设与工作区页面在顶部标签栏右侧。</p>
        </section>
      </div>
    </aside>
  );
}
