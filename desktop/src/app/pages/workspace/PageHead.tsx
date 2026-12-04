export function PageHead({ native }: { native: boolean }) {
  return (
    <div className="page-head">
      <div>
        <h1>工作空间</h1>
        <p>Monaco 编辑、Diff 与 Git 变更；写入只由你的显式操作触发。</p>
      </div>
      <div className="actions">
        <span className={`chip${native ? " ok" : " warn"}`}>
          {native ? "本机命令可用" : "需要桌面端"}
        </span>
      </div>
    </div>
  );
}
