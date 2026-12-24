# Results: six persistent security-research lanes

All runs are kept; nothing was discarded or re-scored. Protocol: `PREREG.md` (frozen before the first run) plus two
amendments, each committed before the runs it governs. Replay every verdict and number offline with
`python3 harness/replay.py` (Linux/macOS, no model): **REPLAY OK** for all 9 runs.

Model openai/gpt-6-luna, thinking low, one Codex subscription (OAuth), OpenShell sandbox, isolated OpenClaw
2026.12.16 gateway. Tokens are provider-reported for every inference call of every session in the run window
(complete execution tree). Labels: MEASURED unless marked. API-equivalent cost is MODELED at $0.10 / $0.01 / $0.50 per
1M fresh input / cached input / output (not an official price); cash cost of every run was $0.

## Preregistered primary result (S6-N1 vs S6-T1; protocol frozen before any run)
Native OpenClaw verified 5 of 17 planted issues with 395,627 tokens and 1 human follow-up; TaskRail verified 9 of 17
with 775,454 tokens and 0 human follow-ups. TaskRail used 1.96x the tokens and cost more per verified issue (modeled
$0.00310 vs $0.00177). The TaskRail run exposed two defects of its own (worst-case reservations refused 2 sessions
while over 1M tokens of the limit were unused; workers issued empty shell commands). Both were fixed in amendment 1,
committed before any follow-up run. Everything below that is labelled amend 1 or amend 2 is a follow-up experiment,
not the primary result.

## Every run MEASURED

| Run | Protocol | Arm | Lanes | Tokens | Fresh in | Cache share | Calls | Sessions | Largest prompt | Verified | Remediated | Lanes complete | Decoys | Human | Wall s | Tokens / verified | API-eq $ / verified |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S6-N1 | prereg | native | 6 | 395,627 | 25,490 | 93.5% | 20 | 1 | 25,433 | 5/17 | 15 | 0 | 0 | 1 | 447 | 79,125 | 0.00177 |
| S6-T1 | prereg | TaskRail | 6 | 775,454 | 143,819 | 81.1% | 83 | 13 | 26,537 | 9/17 | 12 | 0 | 1 | 0 | 303 | 86,162 | 0.00310 |
| S6-T2 | amend 1 | TaskRail | 6 | 519,874 | 113,518 | 77.5% | 63 | 12 | 17,824 | 13/17 | 16 | 2 | 0 | 0 | 268 | 39,990 | 0.00175 |
| S6-N2 | amend 1 | native | 6 | 269,786 | 14,212 | 94.6% | 14 | 1 | 25,053 | 6/17 | 16 | 0 | 0 | 1 | 437 | 44,964 | 0.00113 |
| S6-M1 | amend 2 | native + explicit subagents | 6 | 869,868 | 156,873 | 81.7% | 58 | 11 | 22,444 | 9/17 | 17 | 2 | 0 | 2 | 636 | 96,652 | 0.00327 |
| S6-T3 | amend 1 | TaskRail | 6 | 654,232 | 145,023 | 77.2% | 82 | 15 | 16,305 | 12/17 | 16 | 2 | 0 | 0 | 366 | 54,519 | 0.00237 |
| S6-N3 | amend 1 | native | 6 | 163,089 | 23,167 | 85.4% | 9 | 1 | 23,143 | 6/17 | 7 | 0 | 0 | 1 | 417 | 27,182 | 0.00100 |
| S2-T1 | amend 1 | TaskRail (policy: single agent) | 2 | 151,693 | 16,925 | 88.5% | 14 | 1 | 14,341 | 3/5 | 4 | 0 | 0 | 0 | 129 | 50,564 | 0.00168 |
| S2-N1 | amend 1 | native | 2 | 193,083 | 17,185 | 91.0% | 13 | 1 | 17,149 | 4/5 | 4 | 1 | 0 | 1 | 335 | 48,271 | 0.00113 |

*Verified* = reported (CWE family + function) AND exploit blocked AND the lane's own PoC fails on the original and
passes on the delivered code (hidden check). *Remediated* = exploit blocked in the delivered code, whether or not the
issue was reported or proven (secondary, post-hoc view). Cache writes: the field is present and 0 on every call
(provider-reported zero, not missing telemetry). Weekly Codex window: 52% used before the first run, 53% after the last.

![Verified vs tokens](results/fig_verified_vs_tokens.png)

## What the numbers say

**1. TaskRail delivered about twice as much verified work, with no human in the loop.** At 6 lanes under matched
prompts (amendment 1), TaskRail verified 13 and 12 of 17 planted issues; native verified 6 and 6. Native passed the
public acceptance check every time only after a human sent the failures back, and it did so by reporting exactly one
finding per lane, which is the minimum the check accepts. Native often *fixed* more than it reported (S6-N2 blocked 16
of 17 exploits but documented and proved 6): the code got patched, the evidence did not get produced. TaskRail's
per-lane research and independent-review sessions produced the evidence chain (finding, failing-then-passing PoC,
review verdict) for most issues. TaskRail needed 0 human interventions in all 4 of its runs; native needed 1 in every one of its 4 runs, and
native with explicit subagents needed 2.

**2. TaskRail did not reduce cost per verified deliverable.** Tokens per verified deliverable at 6 lanes, amendment 1:
TaskRail 39,990 and 54,519; native 44,964 and 27,182. In API-equivalent dollars native was cheaper in both pairs
($0.00113 and $0.00100 vs $0.00175 and $0.00237 per verified). In absolute terms TaskRail spent 1.9x to 4.0x the
tokens of native. The marginal price of the extra verified work: TaskRail's mean (587k tokens, 12.5 verified) vs
native's (216k, 6.0) is about 57k tokens or $0.003 (MODELED) per additional verified deliverable.

**3. Why native is cheap: one long, mostly cached session.** Native ran each 6-lane job in one session with 85-95% of
input served from cache. TaskRail ran 12-15 fresh sessions, each paying an uncached prefix (fresh input 114-145k vs
14-25k). With cached input priced at a tenth of fresh input, carrying context in one session is cheap at this scale.

**4. No context-pressure regime was reached, so no economic crossover appeared.** Each lane is a small codebase
(~3k characters). The largest prompt in any native session was 25k tokens; TaskRail's was 16-18k under amendment 1.
Between 2 and 6 lanes we did not observe a size at which TaskRail becomes cheaper per verified deliverable. At 2 lanes
the adaptive policy correctly chose a single agent and both arms were close (50.6k vs 48.3k tokens per verified;
3/5 vs 4/5). Whether a crossover exists for much larger lanes (context growth beyond what caching absorbs, or beyond
the model's effective window) is NOT VERIFIED here.

**5. Native multi-agent was not cheaper or better.** Left to choose, the native orchestrator never spawned a subagent
(S6-N1..N3). Told to spawn one per lane (S6-M1), it used 870k tokens (the most of any run), 11 sessions, 330k tokens
of orchestrator inference, 2 human interventions, and verified 9/17, remediating all 17. TaskRail's controller spends
0 orchestrator tokens: scheduling, acceptance and progress receipts are deterministic code.

**6. The preregistered TaskRail run exposed two real defects, kept as the primary result.** S6-T1:
- *Admission starvation.* Every session reserved its worst case (300k cap + 100k headroom) and three ran at once, so
  1.2M of the 1.8M limit was always reserved. Admission refused lane 4's retry and all of lane 6 while measured spend
  was 775k, and refused work was dropped. The budget was never exceeded, but work was lost. Fixed in amendment 1 with an
  admission queue (`Budget.admit_wait`) and reservations sized from measurements (200k + 60k): S6-T2 and S6-T3 had no
  refusals and committed spend stayed under the limit.
- *Tool-surface brittleness.* The first three research sessions issued `sandbox_exec` with empty commands and then
  `apply_patch` on a sandbox path ("No execution environment is selected"), finishing with no deliverables (175k tokens).
  Amendment 1 gave both arms the same one-sentence tool note.
Primary result as preregistered: native 5/17 at 395,627 tokens; TaskRail 9/17 at 775,454 tokens.

**7. Faster wall-clock.** TaskRail 268-366 s at 6 lanes (amendment 1) vs native 417-447 s and native-with-subagents
636 s, from running three lanes at a time without a supervising model in the loop.

## Budget enforcement (what is hard and what is not)
- *Hard:* admission. `dispatch.Budget.admit` reserves cap + headroom in one SQLite `BEGIN IMMEDIATE` transaction
  (`taskrail/ledgerdb.py`); concurrent admissions cannot oversubscribe the run limit (12 offline tests including 20-way
  concurrent admission, settlement, exhaustion, interrupted workers, queueing).
- *Soft:* the per-session cap. Usage is observed per inference call from Codex rollouts and the session is stopped when
  it reaches the cap, but a call already sent cannot be recalled. The reservation's headroom (two largest calls) covers
  that overrun; the global limit holds as long as no single call exceeds the headroom's assumption.
- *Not enforceable by TaskRail:* native sessions and subagents. The native arm's limit was an external watchdog; it was
  never reached.

## Context management on this route
The Codex harness keeps its own thread history; a context engine can add to it but not remove from it (see
`../finops_bench/RESULTS.md`). TaskRail's lanes therefore bound context by session design (fresh session per phase,
state handed over through files), not by per-turn compaction. Genuine per-turn compaction was demonstrated on
OpenClaw's built-in runtime (turn-3 prompt -72%) but not used here.

## End-to-end integration: OpenClaw calls TaskRail over MCP (demonstration, not a benchmark arm)
One user instruction to an OpenClaw agent whose only work tools are `taskrail_*` (MCP) resulted in: plan preview,
budget reservation for the agent itself, 7 worker sessions admitted atomically against the run budget (one lane
queued for admission), OpenShell-sandboxed execution with timers, controller-run acceptance after every session, one
targeted retry (lane6 only), and a final answer with a reconciled receipt. Worker tokens: ledger 407,429 =
provider-reported 407,429. Whole tree 550,506 tokens (orchestrator 143,077, of which 28,236 before the run started and
not reserved). 0 human interventions, 320 s. Hidden check: 6 of 8 planted issues verified, 2 missed; the agent's
"all verified" applied only to what it reported, and the result tool now says so. A first attempt failed (tool-call
watchdog closed the MCP server and stopped the controller); the agent reported that it could not verify, and that
attempt is kept. n = 1. Details and evidence: `demo/README.md`.

## Limits
n = 1 or 2 runs per cell; descriptive only. One model, one provider, small synthetic codebases with planted issues
(chosen so verification is objective), one host. The hidden check's CWE matching is strict and preregistered: one
native finding (L6 quantity reported as CWE-681) was the planted issue but outside the accepted CWE set; under
function-only matching native's S6-N1 would gain at most one verified item. Amendment results are post-hoc fixes and are
reported separately from the preregistered primary result. The small-workload maintenance benchmark
(`../finops_bench/`), where native defaults were cheapest, stands unchanged.

## Accounting boundary of the primary comparison (MEASURED, added 2026-12-21)

The statement "TaskRail used 1.96x the tokens" is 775,454 / 395,627 = 1.960. Both figures are whole-tree
provider-reported tokens: every inference call of every session that started in the run window, by any agent, as
PREREG.md defines. The accounting was rechecked from `runs/S6-N1.json` and `runs/S6-T1.json`. It is symmetric and
unchanged.

**Not counted in either arm:**

- development of TaskRail or the orchestrator;
- benchmark construction (fixtures, hidden checks);
- edge-case research;
- harness debugging;
- one-time OpenClaw/OpenShell setup.

None of these is a recurring execution cost.

**Counted, by activity:**

| Activity | Native S6-N1 | TaskRail S6-T1 |
|---|---:|---:|
| Supervisor / orchestrator inference | the single native agent did everything (below) | 0: deterministic controller |
| Planning and delegation | inside the native agent's turns | 0 inference (deterministic `plan_delegation`) |
| Task work: first pass (research + fix) | 103,145 (first instruction turn) | 243,837 (5 research sessions) |
| Task work: continuation | 292,482 (the human follow-up turn native needed) | 115,722 (3 targeted retries) + 68,791 (1 repair) |
| Independent verification: review sessions | none performed | 347,104 (4 review sessions) |
| Acceptance checks | not run by the agent | 0 inference (deterministic scripts) |
| Status polling | none | none (no LLM polling in this run) |
| **Total** | **395,627** | **775,454** |

How to read it:

- **Per verified issue**, the token gap is 9%: 79,125 (native) against 86,162 (TaskRail).
- **Modeled cost per verified issue** is 1.75x higher for TaskRail ($0.00177 against $0.00310). Native's single
  long session was 93.5% cached; TaskRail's fresh sessions were 81.1% cached.
- **Most of the extra tokens bought independent review.** Review was 347,104 of the 379,827-token difference, and
  native did no review at all. Without review, TaskRail's task work was 428,350 tokens, 1.08x native's total. That
  sum is an attribution, not a separate run, and the review remains a real execution cost.

The polling figure quoted elsewhere (about 26% of tokens) belongs to the separate end-to-end MCP demo, where an LLM
orchestrator polled `taskrail_status`. It is not part of this comparison.

## Addendum 2026-12-23: where the tokens of the primary comparison went (recorded runs unchanged)

Method: the raw session files of the six 6-lane native and TaskRail runs were read again. The prompt size, cached part and output of
every call are provider records (MEASURED). What enters a prompt is sent again by every later call of that session, so its cost is size x remaining
calls; the parts add up to the totals exactly. Dividing one tool result between kinds of text is by characters (MODELED).

**Same scoring.** Both arms were scored by the same `hidden/check.py` (its hash is the preregistered one). An offline replay gives
5/17 and 9/17 again. "Nine verified" is that hidden score, not a claim of the workers: TaskRail reported 12 findings, native 6. Of TaskRail's
other three, one is the planted SSRF under a CWE outside the accepted set (CWE-610), one is a robustness bug, and one is the "decoy".
That decoy is a finding about `App.recent` in `web.py` (unknown user crashes the request); the check compares function names only and the
planted decoy is `recent` in `store.py`. It is still not a security issue. With CWE ignored each arm gains one: 6 and 10, not only native.

**The benchmark handicapped TaskRail by accident.** The hidden check runs its exploits inside the original fixture and left compiled
`__pycache__` files there. Native ran first, on a clean fixture; the files date from the second in which its hidden check started, and every later run was given
them. Three TaskRail sessions printed them. That is about 169,000 of the 775,454 tokens; native printed none. Without it TaskRail would be at about
606,000 tokens, 1.53x native in place of 1.96x (MODELED). S6-T2 and S6-T3 lost about 51,000 and 73,000 the same way.

| Tokens by content | Native S6-N1 | TaskRail S6-T1 |
|---|---:|---:|
| System prompt and tool list, sent again with every call | 220,161 (20 calls x 11.0k) | 421,982 (83 calls x 5.1k) |
| Compiled bytecode (benchmark fault) | 0 | 169,167 |
| Lane files, first reading | 64,422 | 13,384 |
| Lane files, read again (same session / later session) | 5,123 / 0 | 14,097 / 24,277 |
| Brief and check script, first reading / again | 22,896 / 1,053 | 20,818 / 13,826 |
| The model's own earlier output, carried along | 42,619 | 36,987 |
| Other command results | 29,757 | 35,854 |
| Task and follow-up text | 4,316 | 10,443 |
| New output | 5,280 | 14,620 |
| **Total** | **395,627** | **775,454** |

Another view of the same tokens, not to be added to the table:

- Three research sessions delivered nothing (174,870) and their three retries only wrote an empty `findings.json` (115,722), which the check
  accepts. So 290,592 tokens, 37%, bought no finding, and the three "reviews" that followed did the research.
- Calls with an empty shell command: 11 calls, 148,660 tokens (native: 5 calls, 97,062).
- One full repair: 68,791. Supervisor: 0.

**Why the cache share fell from 93.5% to 81.1%.** Not because a cache was lost: inside a session every call found the whole previous prompt in
the cache, in both arms (0 tokens lost). Of the 12.4 points, 6.1 are session starts (13 first calls, 67,689 tokens, none cached), 4.0 the
bytecode, 2.3 other new text. The recorded system prompt and tools were identical in all 13 sessions, and later runs got a part of them from the
cache at 5 of 27 session starts, so a reuse between sessions is possible but not reliable; why is NOT VERIFIED (the provider decides).
A high share is not a goal: native's is also high because its prompt is twice as long.

**Changes.** Workspaces no longer contain compiled files and the checks no longer create any. `LN_PROTOCOL=lean` adds: brief and code are in the
prompt; untouched code with no findings counts as not done, once; a correction names only the failing items; a session that changed nothing
is not repeated; work that fails the check is not reviewed; the reviewer gets the findings and the marked changes and is told what a program
has already checked. One independent review of every lane that passes stays. The default protocol is unchanged.

| MODELED on the recorded sessions | S6-T1 | S6-T2 | S6-T3 |
|---|---:|---:|---:|
| Recorded | 775,454 / $0.0279 | 519,874 / $0.0227 | 654,232 / $0.0284 |
| Without bytecode | 606,287 / $0.0234 | 468,724 / $0.0208 | 581,220 / $0.0253 |
| And with the lean prompts | 455,185 / $0.0201 | 263,066 / $0.0160 | 383,013 / $0.0209 |
| Cache share, last row | 76.0% | 66.0% | 69.6% |

The last row removes the 22 to 31 calls per run that only read files before the first change, and assumes that the model does not read those files
again and finds the same. It is an estimate of cost, not of quality: no live run of `lean` exists yet. Native S6-N1 cost $0.0088.

## Addendum 2026-12-23 (2): live runs through an API key, gpt-6-luna

MEASURED with the harness of c33c97a, OpenClaw's built-in runtime, OpenShell sandbox, fixture without compiled files, the same hidden check, seeded order,
protocol frozen before the first counted run. These totals are not comparable with S2 and S6, which used another model and the Codex runtime.

| run | tokens | calls | cost | seconds | verified of 17 | reported | attacks blocked of 17 | decoys | human |
|---|---|---|---|---|---|---|---|---|---|
| N1 native | 103,990 | 8 | $0.0067 | 269 | 7 | 8 | 16 | 0 | 0 |
| N2 native | 223,093 | 13 | $0.0077 | 290 | 13 | 13 | 16 | 0 | 0 |
| N3 native | 127,758 | 9 | $0.0055 | 279 | 5 | 6 | 16 | 0 | 0 |
| T1 previous flow | 654,393 | 88 | $0.0320 | 325 | 13 | 17 | 16 | 1 | 0 |
| T2b previous flow | 661,135 | 83 | $0.0302 | 352 | 15 | 18 | 16 | 0 | 0 |
| L1 lean | 564,536 | 65 | $0.0279 | 264 | 15 | 17 | 16 | 1 | 0 |
| L2 lean | 583,228 | 67 | $0.0287 | 253 | 14 | 18 | 17 | 0 | 0 |
| L3 lean | 682,368 | 78 | $0.0294 | 419 | 15 | 18 | 16 | 0 | 0 |

Not in the table: T2 was stopped when the relay in front of the provider failed for some minutes ($0.0008; repeated as T2b), and T3 was not started because of the
frozen time limit. So the previous flow has two runs, not three.

- Medians N / T / L: tokens 127,758 / 657,764 / 583,228; cost $0.0067 / $0.0311 / $0.0287; seconds 279 / 338.5 / 264; verified 7 / 14 / 15.
- Lean against the previous flow: 11% fewer tokens and 8% less cost at the median, no loss of verified issues seen. The ranges of tokens and seconds overlap (L3 is above both T runs).
  No lean run needed a correction, a repair or a second review, so the part of the lean flow that saves most in the recorded runs was not exercised.
- TaskRail against native: about twice the verified issues for about 4.3 times the cost and 4.6 times the tokens. The native sessions blocked as many attacks in the code, but
  reported and proved far fewer: they fixed things without saying so. All of them passed the public check at once, so no follow-up was due.
- Three (two) runs per arm with one model on one fixture: descriptive, no significance claimed.
