import type { RunDetail } from "./types";

const RISK_ORDER: Record<string, number> = {
  LOW: 1,
  MEDIUM: 2,
  HIGH: 3,
  CRITICAL: 4,
};

/**
 * The ceiling the runtime enforces after applying its tightening rules.
 *
 * The stored max_risk_level is the requested policy, not always the effective
 * one: Team Run roots are inserted as restricted with the default CRITICAL
 * value, and read-only runs are clamped to LOW in resolve_policy(). Mirror the
 * deliberate clamping from services/agent_runtime/tool_policy.py here so the
 * UI cannot advertise a wider policy than the run actually received.
 */
export function effectiveRiskCeiling(
  detail: Pick<RunDetail, "max_risk_level" | "permission_mode" | "sandbox_profile"> | null,
  fallbackSandboxProfile: string | null,
): string | null {
  const recorded = detail?.max_risk_level?.trim().toUpperCase() || null;
  if (!recorded) return null;
  if (detail?.permission_mode === "read_only") return "LOW";
  const sandbox = (detail?.sandbox_profile ?? fallbackSandboxProfile ?? "").trim().toLowerCase();
  if (sandbox === "restricted" && (RISK_ORDER[recorded] ?? 99) > RISK_ORDER.MEDIUM) {
    return "MEDIUM";
  }
  return recorded;
}
