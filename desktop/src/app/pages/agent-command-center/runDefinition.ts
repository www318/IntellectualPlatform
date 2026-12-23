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

function valueText(value: unknown): string | null {
  if (typeof value === "string" && value.trim()) return value.trim();
  if (typeof value === "number" && Number.isFinite(value)) return String(value);
  return null;
}

function snapshotText(source: RunDefinitionSource | null | undefined, field: string): string | null {
  return valueText(readSnapshot(source)?.[field]);
}

/** Display fields read from the persisted definition snapshot without exposing its prompt or policy. */
export interface RunDefinitionSummary {
  name: string | null;
  agentVersion: string | null;
  runModel: string | null;
  maxSteps: number | null;
  tools: string[] | null;
  description: string | null;
}

export function summarizeRunDefinition(
  source: RunDefinitionSource | null | undefined,
): RunDefinitionSummary | null {
  const snapshot = readSnapshot(source);
  if (!snapshot) return null;
  const rawTools = snapshot.tools;
  const tools = Array.isArray(rawTools)
    ? rawTools
        .map((tool) => {
          if (typeof tool === "string") return tool.trim();
          if (tool && typeof tool === "object") {
            const name = (tool as { name?: unknown }).name;
            return typeof name === "string" ? name.trim() : "";
          }
          return "";
        })
        .filter((name) => name.length > 0)
    : null;
  const rawMaxSteps = snapshot.max_steps;
  return {
    name: valueText(snapshot.name),
    agentVersion: valueText(snapshot.agent_version),
    runModel: valueText(snapshot.run_model),
    maxSteps:
      typeof rawMaxSteps === "number" && Number.isFinite(rawMaxSteps) ? rawMaxSteps : null,
    tools,
    description: valueText(snapshot.description),
  };
}

/** Display only the run_model actually persisted for this run; never infer a platform default. */
export function runModelFromDefinition(source: RunDefinitionSource | null | undefined): string | null {
  return snapshotText(source, "run_model");
}

/** The definition snapshot may still name the agent when the detail has no flat agent name. */
export function runNameFromDefinition(source: RunDefinitionSource | null | undefined): string | null {
  return snapshotText(source, "name");
}
