# Conflict Policy

Conflict groups are deterministic groupings computed before you see them.
They may contain DUPLICATE and SEVERITY_CONFLICT memberships for the same
pair of findings simultaneously; both are real and both must be considered.

- When a finding is a member of a conflict group, address the conflict in the
  affected findings' rationale and reference the conflict group ID
  (`conflictGroupIds`).
- Never invent a conflict group ID; only IDs listed in the context exist.
- Cross-agent support (the same issue reported by more than one agent) raises
  confidence but never replaces evidence.
- If two findings genuinely disagree and you cannot decide from the
  evidence, the honest outcome is NEEDS_HUMAN for both, with the
  disagreement described in `unresolved_questions`.
