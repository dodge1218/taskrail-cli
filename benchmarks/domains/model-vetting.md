# Profile: model vetting (alpha spec)

Unit of work: decide whether a candidate model can take a role (for example "worker for tier-1 coding tasks") compared with an incumbent.

Design: paired. The same tasks, the same acceptance checks, the same harness, one arm per model, fixed before running. Tasks are held out (not used to tune prompts) and the contamination risk is stated.

Metrics: verified success with intervals, tokens and cost per verified success (each cost kind separate), refusal and timeout counts (kept as failed runs), and regressions against the incumbent on any task it solved.

Reading: a candidate is "vetted for the role" only if its success interval is not below the incumbent's and cost per verified success is lower; overlapping intervals are reported as inconclusive and need more runs, never as parity.
