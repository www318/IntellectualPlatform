import type { RunFilesScope } from "./types";

/** Parse a persisted files scope; the API returns JSON text, but older callers may pass the object directly. */
export function parseFilesScope(
  raw: string | RunFilesScope | null | undefined,
): RunFilesScope | null {
  if (!raw) return null;
  if (typeof raw === "string") {
    try {
      const parsed = JSON.parse(raw) as unknown;
      return parsed && typeof parsed === "object" ? (parsed as RunFilesScope) : null;
    } catch {
      return null;
    }
  }
  return typeof raw === "object" ? raw : null;
}

/** Render a persisted files scope consistently in the Inspector and the full run detail page. */
export function RunFilesScopeValue({
  scope,
  missingTitle = "运行详情未提供 files_scope",
}: {
  scope: RunFilesScope | null;
  missingTitle?: string;
}) {
  if (!scope) {
    return (
      <span className="acc-missing" title={missingTitle}>
        未提供
      </span>
    );
  }
  const allowed = scope.allowed_paths?.length ? scope.allowed_paths.join("、") : "无允许路径";
  const denied = scope.denied_paths?.length ? scope.denied_paths.join("、") : "无拒绝路径";
  return (
    <>
      <code title="运行详情中的 files_scope">{allowed}</code>
      <small className="acc-kv-hint">
        Read {scope.read_permissions ? "on" : "off"} · Write {scope.write_permissions ? "on" : "off"} · Delete{" "}
        {scope.delete_permissions ? "on" : "off"}
      </small>
      <small className="acc-kv-hint">拒绝 {denied}</small>
    </>
  );
}
