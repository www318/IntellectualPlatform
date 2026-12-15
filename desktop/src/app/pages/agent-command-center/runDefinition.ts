/** The persisted definition snapshot is the only model/agent identity older runs still carry. */
export interface RunDefinitionSource {
  definition_snapshot?: string | Record<string, unknown> | null;
}

function readSnapshot(source: RunDefinitionSource | null | undefined): Record<string, unknown> | null {
  const raw = source?.definition_snapshot;
  if (!raw) return null;
  let snapshot: unknown = raw;
  if (typeof raw === "string") {
    try {
      snapshot = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)) return null;
  return snapshot as Record<string, unknown>;
}

function snapshotText(source: RunDefinitionSource | null | undefined, field: string): string | null {
  const value = readSnapshot(source)?.[field];
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** Display only the run_model actually persisted for this run; never infer a platform default. */
export function runModelFromDefinition(source: RunDefinitionSource | null | undefined): string | null {
  return snapshotText(source, "run_model");
}

/** The definition snapshot may still name the agent when the detail has no flat agent name. */
export function runNameFromDefinition(source: RunDefinitionSource | null | undefined): string | null {
  return snapshotText(source, "name");
}
