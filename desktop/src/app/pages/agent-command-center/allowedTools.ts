/** Parse the persisted run policy for tool-name allowlists. */
export function parseAllowedTools(
  raw: string | string[] | null | undefined,
): string[] | null {
  if (raw == null) return null;
  let parsed: unknown = raw;
  if (typeof raw === "string") {
    try {
      parsed = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!Array.isArray(parsed) || parsed.some((name) => typeof name !== "string")) return null;
  return parsed.map((name: string) => name.trim()).filter(Boolean);
}
