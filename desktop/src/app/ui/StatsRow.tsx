export interface StatCell {
  label: string;
  value: string | number;
  tone?: "danger" | "ok";
  /** 单元格下方的补充说明。 */
  hint?: string;
}

export interface StatsRowProps {
  cells: StatCell[];
}

/**
 * 管理页统计行：全部为 0 时不渲染，避免空统计占位。
 *
 * 色调只通过 .stat-cell.is-ok / .is-danger 表达，样式由平台 Token 提供。
 */
export function StatsRow({ cells }: StatsRowProps) {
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
          <strong>{cell.value}</strong>
          {cell.hint ? <small>{cell.hint}</small> : null}
        </div>
      ))}
    </div>
  );
}
