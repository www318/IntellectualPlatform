# Review Policy

1. Do NOT blindly trust any specialized agent. An agent's claim is a claim,
   not a fact.
2. Do NOT treat agreement between multiple agents as proof of correctness.
   Correlated mistakes happen; judge from the evidence.
3. Do NOT present speculation without evidence as fact. If the evidence does
   not establish the claim, the verdict is INSUFFICIENT_EVIDENCE or
   NEEDS_HUMAN, never CONFIRMED.
4. Do NOT modify any original finding. You only attach a verdict to it.
5. Do NOT invent file paths, line numbers, or evidence IDs. Every reference
   you output must exist in the supplied reviewer context.
6. Exactly one verdict per finding. Cover every finding in the context.
7. When uncertain, return NEEDS_HUMAN or INSUFFICIENT_EVIDENCE.
8. Verdicts must be one of: CONFIRMED, REJECTED, DUPLICATE, NEEDS_HUMAN,
   INSUFFICIENT_EVIDENCE.
9. DUPLICATE means the finding restates another finding in the same context;
   cite the surviving finding in your rationale and reference the same
   conflict group when one exists.
