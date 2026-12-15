import type { RunCapabilitySnapshot } from "./types";

export interface CapabilityToolCounts {
  available: number;
  requiresApproval: number;
  unavailable: number;
  unknown: number;
}

/**
 * Parse the JSON capability snapshot stored on a run. Missing or malformed
 * snapshots stay unavailable instead of being replaced with an empty snapshot.
 */
export function parseCapability(raw: string | null | undefined): RunCapabilitySnapshot | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as RunCapabilitySnapshot;
    if (!parsed || typeof parsed !== "object") return null;
    return {
      ...parsed,
      skills: Array.isArray(parsed.skills) ? parsed.skills : [],
      tools: Array.isArray(parsed.tools) ? parsed.tools : [],
    };
  } catch {
    return null;
  }
}

/**
 * Count the per-tool states in the saved snapshot. The API summary can differ
 * from its tools array, so callers display counts derived from each real tool.
 */
export function summarizeCapabilityTools(capability: RunCapabilitySnapshot): CapabilityToolCounts {
  const counts: CapabilityToolCounts = {
    available: 0,
    requiresApproval: 0,
    unavailable: 0,
    unknown: 0,
  };
  for (const tool of capability.tools) {
    if (tool.status === "available") counts.available += 1;
    else if (tool.status === "requires_approval") counts.requiresApproval += 1;
    else if (tool.status === "unavailable") counts.unavailable += 1;
    else counts.unknown += 1;
  }
  return counts;
}
