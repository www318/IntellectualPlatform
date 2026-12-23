import { runStatusMeta } from "../../ui";

/** 运行结果 chip：`partial` 是部分完成，不是账本的数据缺口。 */
export function RunStatusChip({ status }: { status: string }) {
  const { label, tone } = runStatusMeta(status);
  return <span className={`chip${tone ? ` ${tone}` : ""}`}>{label}</span>;
}
