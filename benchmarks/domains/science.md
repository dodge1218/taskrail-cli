# Profile: scientific computing (alpha spec)

Unit of work: reproduce a published or reference computed quantity within a stated tolerance, using public inputs only.

Acceptance: a check script compares the produced value with the reference and exits 0 only inside the tolerance (tolerance and reference source written before any arm runs). `success` = check passed on a fresh run.

Costs kept separate: LLM tokens and cost (as in the base schema) and **`compute_usd`** for GPU/CPU time, never merged with API cost. Record wall time (`latency_s`) and calls. Report uncertainty: more than one run per arm, and say when the reference itself has error bars.

Metrics: verified reproductions, tokens and compute per verified reproduction, failures kept. Do not claim a physical result from a benchmark run; this profile measures workflow cost and verified agreement, not new science.
