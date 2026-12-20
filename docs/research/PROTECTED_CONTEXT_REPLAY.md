# Protected context, deterministic pruning and verification-directed recovery: zero-inference replay

Status: **a replay of context assembly, not a task-success experiment.** No model was called and nothing was spent. It measures whether a rule is *visible* in the
context a policy would build (retention). It does **not** measure whether a model *obeys* a visible rule (compliance), which needs model calls and is not measured.
Code: `taskrail/protected.py`, `bench/protected_replay.py`, fixtures `bench/protected/make_unseen.py`, results `benchmarks/protected/replay_*.json`.
Detector and harness were frozen in commit `97af534` before the unseen fixtures were generated (manifest sha256 `2060828e...ab171`).

## Design rule
Do not predict what is important; decide what is **safe to remove**. (1) Protected context: the task and acceptance criteria are never pruned, and every
*normative* sentence (must / never / always / shall / required / exactly / only / rounded ...) of every *active* history record goes into an obligation ledger that quotes the
original sentence with its source. Records that state they are superseded, rejected, deprecated or withdrawn leave a pointer instead. (2) Deterministic pruning: repeated
reads, reads made obsolete by a later write and duplicate tool outputs are archived with a pointer. (3) Working state: an append-only file the agent writes during its
normal calls. (4) Recoverable memory: everything pruned stays retrievable. Model-written summaries are never authoritative.

## Arms replayed
| arm | meaning |
|---|---|
| A | Exp. 3 incremental delivery (existing code, 6,000-token delta per step group, append-only) |
| B | A's deliveries, then ContextClaw-style pruning: a file read older than one turn is cut to its first 100 + last 100 characters |
| C | A + the full obligation ledger + a one-line-per-record catalog |
| D | A + ledger sentences retrieved per step group (BM25 over sentences, 1,500 tokens per group) |
| V | D + **verification-directed recovery**: a rule still not visible is looked up with the text its failed acceptance check printed (the harness-internal rule id is removed) |

## Development set (Exp. 3 corpus: 157 records, ~132k tokens; 5 tasks, 16 required rules)
| arm | rule visible | mean context | note |
|---|---:|---:|---|
| A Exp. 3 incremental | 7/16 (44%) | 10.1k | **ADR-040 / changelog rule missed in 5/5 tasks**, reproducing the Exp. 3 failure (source never in context) |
| B pruning alone | 2/16 (12%) | 4.3k | cuts mid-document rules; modelled cache-prefix rewrite 12.6k-18.0k tokens per task |
| C protected ledger | 16/16 (100%) | 30.9k | ledger 697 sentences ~19.8k tokens; ~670-685 entries per task belong to no required rule |
| D sentence retrieval | 7/16 (44%) | 11.6k | no gain: vague step wording still misses the rule |
| V failed-check recovery | 13/16 (81%) | 11.8k | recovers the changelog rule in 5/5 tasks; misses F1 and F11 (their checks print no usable message) |

Context reduction versus the 132k-token full history: A -92%, B -97%, C -77%, V -91% (estimated tokens). Additional inference calls: 0 in every arm. Ledger build: ~0.1 s.

## Unseen set (author-written fixtures: 60 filler records + 6 planted rules + 3 misleading records; 4 tasks, 6 required rules)
A 5/6, B 1/6, C 6/6, D 6/6, V 6/6; mean context 1.9k / 1.0k / 3.6k / 2.1k / 2.1k tokens. Misleading constraints surfaced: 0/3 per task. The two *marked* ones
(superseded, rejected) are excluded by the structural status rule (tested). The third (an unmarked, contradicted rule) was **not surfaced only because its wording has no
normative keyword**: that is luck, not discrimination, and an unmarked contradicted rule that does contain "must" would be surfaced.

## What this does and does not show
- Shows: the Exp. 3 changelog failure is a *delivery omission*, reproduced deterministically; pruning alone (B) loses mid-document rules; a protected ledger fixes retention but is large and
  imprecise (about 2-3% of its entries matter for a task); failed-check text is a cheap, zero-inference trigger that recovers most missed rules (9 of 11 missed rules on the development set).
- Does not show: that models comply with rules they can see (the ARCBench finding below is that most violations occur while the rule is still in context); that V improves verified task success; anything about latency or
  provider cache behaviour (B's cache cost is modelled). The unseen set is small, written by the author of the detector, and easy (A already 83%); it is underpowered and
  cannot support a generalization claim. The development numbers are not unseen results (the detector was designed with the failing rules known).
- Next, if approved: a small paired pilot on the prepaid Codex lane with a compliance measure (the check passes), arms A / V / C.

## Addendum (2026-12-20): detector change after the freeze
After the independent review the sentence detector was widened (headings, list items and table rows are scanned; minimum length 12 -> 8) and earlier-read pruning now requires identical content. The ledger grew from 697 to 701 sentences on the development corpus; the headline arm results are unchanged (re-run output: `benchmarks/protected/replay_*_detector2.json`; the originals recorded at the freeze commit `97af534` are kept). The frozen contract is now also an authoritative obligation source (`protected.contract_obligations`), which the replay does not exercise. Keyword extraction remains unable to find a requirement written without a normative word.
