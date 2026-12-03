import { EXTENSION_GROUPS } from "../../modes";
import type { ViewName } from "../../router";
import { useNavigate } from "../router";

export function MorePage() {
  const navigate = useNavigate();
  const total = EXTENSION_GROUPS.reduce((sum, group) => sum + group.items.length, 0);

  function openModule(view: ViewName) {
    navigate(view);
  }

  return (
    <section className="view active" data-panel="more">
      <div className="more-hero">
        <div className="more-hero-copy">
          <h1>扩展中心</h1>
          <p>侧边栏只保留日常入口，配置、编排、集成与观测集中在这里。共 {total} 个模块，按组浏览，或直接用 ⌘K 搜索跳转。</p>
          <div className="more-hero-tags">
            <span className="chip brand">{total} 个模块</span>
            <span className="chip">⌘K 直达</span>
            <span className="chip">租户隔离</span>
          </div>
        </div>
      </div>

      {EXTENSION_GROUPS.map((group) => (
        <section className="more-group" key={group.label}>
          <div className="more-section-head">
            <h2>{group.label}</h2>
            <span>{group.items.length} 个模块</span>
          </div>
          <div className="more-grid">
            {group.items.map((item) => (
              <button className="more-card" type="button" key={item.view} onClick={() => openModule(item.view)}>
                <span className="more-card-top">
                  <span className="more-card-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.6"
                      strokeLinejoin="round"
                      dangerouslySetInnerHTML={{ __html: item.icon }}
                    />
                  </span>
                  <span className="more-card-state"><i></i>可用</span>
                </span>
                <strong>{item.label}</strong>
                <span className="more-card-desc">{item.desc ?? ""}</span>
                <span className="more-card-foot">打开模块</span>
              </button>
            ))}
          </div>
        </section>
      ))}

      <p className="table-foot">需要管理员权限；普通成员访问会收到 403。高风险操作会写入审计，不会越过审批。</p>
    </section>
  );
}
