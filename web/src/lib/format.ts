export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "-";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function fileBadge(filename: string): string {
  const suffix = filename.split(".").pop();
  return (suffix ?? "FILE").slice(0, 4).toUpperCase();
}

export function pageLabel(start?: number | null, end?: number | null): string {
  if (!start) return "";
  if (!end || end === start) return ` · 第 ${start} 页`;
  return ` · 第 ${start}—${end} 页`;
}

/** Short id for list rows; the full id stays on the tooltip. */
export function shortId(value: string): string {
  return value.length > 8 ? value.slice(0, 8) : value;
}

export function formatDateTime(value?: string | null): string {
  if (!value) return "从未";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function formatDate(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleDateString();
}

/** 金额统一按 4 位小数展示；币种来自服务端，不在界面换算。 */
export function formatMoney(value: number, currency = "USD"): string {
  if (!Number.isFinite(value)) return "-";
  return `${value.toFixed(4)} ${currency}`;
}
