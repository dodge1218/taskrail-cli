# Draft preregistration for experiment 2 (NOT approved, NOT run)

Motivation (docs/PILOT_RESULT.md): guarded execution did not cut requests on 3-request tasks, and our own logs show cost is dominated by the
context carried per request (about 185k tokens per request in a long session), not by the number of boundaries. Experiment 2 therefore tests
**cheaper requests**, with guarded plans as one arm.

## Question
At equal verified success, do bounded-context nodes and incremental context reduce USD and tokens per verified success on long-horizon,
context-heavy tasks, compared with a single long-context agent?

## Tasks (to be written and frozen before any run; hashes in freeze.json)
8 to 12 tasks, each needing 10+ dependent steps and starting with 60k to 120k tokens of realistic read-only background (a repo, logs, docs),
with an independent check.py. At least half require a failing-test diagnose-fix loop so that plans cannot pre-author the chain.

## Arms (same model, same tasks, same checks)
1. native long-context agent (the current router worker)
2. guarded (`--guarded`)
3. bounded-context nodes: a coordinator splits the task into mechanical and reasoning steps; mechanical steps run in fresh small-context workers
   that receive only content-addressed references to the evidence they need (to be built; deterministic splitter first, no model)
4. arm 3 + guarded

## Measures and analysis
As in PREREG.md, plus: tokens and USD of every participating model call including the coordinator, retries, fallbacks and verification;
human interventions (zero allowed; a run needing one counts as failed). USD and tokens per verified success; paired by task and block.

## Budget estimate (from the pilot: about $0.0005 per tiny run)
A 100k-token-context haiku run costs roughly $0.05 to $0.15. 10 tasks x 4 arms x 5 blocks = 200 runs = about $10 to $30. Needs a new explicit cap.
Smaller first step: 6 tasks x 3 arms x 4 blocks = 72 runs, about $3 to $10.

## Stop rules
Same as PREREG.md: blocked randomization, hard cap, no dropping or re-running runs, nothing edited after launch.
