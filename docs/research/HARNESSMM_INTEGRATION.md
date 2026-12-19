# HarnessMinusMinus (HarnessMM): integration decision

Source inspected: a shallow local clone of `github.com/microsoft/HarnessMinusMinus` (Apache-2.0; paper arXiv:2610.32813).
Nothing was run beyond its synthetic, provider-free example (`node examples/guarded_reuse.mjs`, passes). No paid calls.
Labels: MEASURED (we ran it), REPORTED (their claim, not reproduced by us), INFERENCE.

## What it is
A harness is modelled as an Executable Decision Graph (EDG). At one model turn the model **pre-authors** a short list of
literal tool calls, each with a guard on the previous receipt (`return_code == 0`, `stdout_contains`, `stderr_empty`, ...).
Guarded Decision Reuse (GDR) checks the guard on the real receipt; Certified Callback Substitution (CCS) then runs the stored
call with its exact arguments and writes a certificate (tool receipt + id of the model request that was skipped). If a guard
fails, an argument is missing or a tool errors, control falls back to a normal model request. Recursive self-improvement (RSI)
searches graph edits on training tasks, keeps an edit only if success holds and total tokens fall, then freezes rules for a
held-out test. Complete-task accounting counts every physical call, including failed and selector calls.

## Their numbers (REPORTED, not reproduced)
HumanEval, Codex: 66.72k to 47.02k tokens/task (-29.54%) at 90.82% success; their own REPRODUCE.md marks it **External**
(needs their metering evidence), and says the three headline comparisons use **Qwen3.5-4B**. Only MBPP-sanitized is recomputable
offline. Transfer to frontier models, long sessions and cached-prefix pricing is INFERENCE, not shown.

## Comparison with TaskRail
| Mechanism | TaskRail today | HarnessMM | Verdict |
|---|---|---|---|
| Spend control | reserve-then-settle ledger, per-lane caps, fail closed | none comparable | **ours** |
| Provider routing, privacy lanes | router with lanes, `shared_data`, `--private` | none | **ours** |
| Transcript audit | `taskrail-audit` (Claude + Codex, cache-aware, sanitized) | token accounting for their own runs only | **ours** for fleet logs |
| Task spec, proof, gates | TASK.md, proof packet, runner-recorded gates | none | **ours** |
| Paired native-vs-rail benchmark | `bench/` (not yet run for real) | paper protocol, 20/20/60 frozen partition | similar; theirs is more rigorous |
| Prompt-cache keys | stable cache key per task | not their focus | ours |
| Executable decision graph | **absent** | yes | theirs |
| Guarded reuse of a planned action | **absent** | yes (guard schema, admission threshold ~1k tokens) | theirs |
| Certified substitution + receipts | **absent** (ledger records model calls only) | yes | theirs |
| Persistent decision bank | **absent** | yes | theirs; privacy risk (below) |
| Recursive harness optimization | **absent** | yes | theirs; needs many paid training runs |
| Complete-task token accounting | partial: ledger per call, audit per session | per task incl. selector and failed runs | theirs is stricter |

## Reuse under Apache-2.0
Allowed with attribution (keep LICENSE and NOTICE text, state changes). **Decision: do not vendor code.** The reference
controller is JavaScript on Node; TaskRail is stdlib-only Python, so vendoring adds a runtime dependency and a second
language. We reimplement the small guard semantics ourselves and credit the paper and repo in docs. If code is ever copied,
add their NOTICE paragraph. TaskRail is MIT; Apache-2.0 files keep their own header.

## Can TaskRail join their benchmark as an arm?
Not today, and not cheaply. Their arms plug in at a native model-to-tool boundary (`NativeBankBoundary`,
`TerminalBankProvider`, `ExecutableSubdag`) inside their runners, with their frozen partition, scorer and metering.
Their Codex result cannot be reproduced without their evidence, and a fresh run needs model access (paid). TaskRail is a
rail around an external agent plus a router worker, so the honest arm is "Codex + TaskRail-GDR" built on the same boundary.
INFERENCE: feasible after a Python GDR layer exists; do not start before a local paired result.

## Decision
1. **Implemented now (this change):** a *decision-reuse headroom* metric in `taskrail-audit`. It measures, in real logs, how
   many model requests were only a tool call right after a clean tool result: the population GDR/CCS can address.
2. **Next (needs approval, small):** a Python `guarded plan` for the router worker: the model authors up to N literal shell
   steps with `return_code`/`stdout_contains` guards; the rail runs them, logs a certificate in the existing ledger, and falls
   back to the model on any guard miss. Local tests with a stub model first, no spend. Privacy: no persistent bank across
   tasks by default (a bank stores commands and receipts, which can hold secrets); per-task only, redacted by the existing policy.
3. **Later, only with budget approval:** paired run (native vs guarded) on `bench/` tasks, ~20 runs per arm, success verified
   by `check.py`. Until then every saving is MODELED.
4. **Not adopting:** RSI (many paid training runs, poor fit for subscription lanes), their full graph editor, the pi extension.

## First result from our logs (MEASURED counts; headroom is a CEILING)
See the audit section "Decision-reuse headroom". On our corpus (Claude, 20,292 tool-using requests): 15,180 (74.8%) were tool-only
after a clean result, $1,095 API-equivalent; narrowly, shell-after-clean-shell was 10,139 requests, $638, with 2,172 runs of two or more.
This ceiling is loose because a hidden-reasoning model emits tool-only turns constantly; it cannot tell whether the next
command was knowable one step earlier. It ranks where to try guarded plans. It is not a saving, and it overlaps the other
opportunities in the audit.
