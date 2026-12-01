const PLACEHOLDER_TITLE: Record<string, { title: string; desc: string }> = {};

export function renderPlaceholder(view: string): string {
  const meta = PLACEHOLDER_TITLE[view] ?? { title: "页面", desc: "这一屏还没有实现。" };

  return `<div class="page-head">
      <div>
        <h1>${meta.title}</h1>
        <p>${meta.desc}</p>
      </div>
      <div class="actions"><span class="chip">后续阶段</span></div>
    </div>

    <section class="panel">
      <div class="panel-body" style="padding:30px 24px;text-align:center">
        <div class="empty-mark" style="margin:0 auto 12px">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M4 6h16M4 12h16M4 18h10"/></svg>
        </div>
        <h2 style="font-size:15px;font-weight:650">这一屏还没有接入</h2>
        <p style="margin-top:6px;font-size:12px;color:var(--muted)">${meta.desc}</p>
        <button class="btn primary" type="button" style="margin-top:14px" data-nav="chat">回到对话</button>
      </div>
    </section>`;
}
