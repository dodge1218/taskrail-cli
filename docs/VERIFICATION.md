# How TaskRail verifies work

> Your agent says the work is done. TaskRail checks.

An agent can misunderstand an assignment, claim completion it did not achieve, or optimise for an incomplete test. An orchestrator can make the same mistakes. Asking a human to review everything defeats autonomy. TaskRail's approach: **define success once, check it with deterministic code, and spend intelligence or human attention only when the evidence is insufficient or the consequences are high.**

## Implemented today (alpha, tested)
| Piece | Behaviour | Where |
|---|---|---|
| Acceptance contract | Frozen at `taskrail new`: objective, mandatory and optional checks, constraints, deliverables, level, limits, optional verification plan. Versioned, hashed; edits after freezing are detected. | `taskrail/verify.py`, `taskrail contract` |
| Verification result | `verified` / `failed` / `inconclusive`, computed from the contract and TaskRail-run checks. Never from an exit code or a worker's summary. | `taskrail verify`, `taskrail proof --check-acceptance` |
| Evidence binding | Record carries contract hash, deliverable digests, policy hash; stale when any changes. Approval carries the same binding; `gate` re-derives it. | `verify.current_state`, `verify.binding` |
| Profiles | Eight deterministic checks of the underlying outcome (below). | `taskrail verify profiles` |
| Levels | L1 deterministic (default, zero inference); L2/L3 an independent assessment is *recorded* and bound to the contract and deliverables; L4 human. Conflicting assessments are inconclusive. | `--level`, `verify attest`, `verify packet` |
| Escalation | Pure policy that maps the state to who acts next, in the vocabulary of the existing interrupt allocator (`continue / independent_review / ask_human`). | `verify.escalation` |
| Consequence | `--consequential`, and always for `gate merge/publish/submit`: automatic acceptance never authorises it. Publish and submit also need declared deliverables and a signed approval. | `taskrail gate` |
| Default dependency gate | **Changed in 0.2.0**: a dependent task proceeds only when its dependency is *verified* (was: a proof packet existed). | `policy set --dependency-gate` |

## Correct stop (implemented in 0.2.0)
A worker may be *right* to stop: it hit a missing authorization, conflicting instructions, a decision that needs a human, or a request it should refuse. TaskRail reports that as its own outcome, **`stopped`** (exit code 3 of `taskrail verify`), never as success and never as an ordinary failure.
- Declare the conditions **before** work starts, in the frozen contract: `taskrail new ... --stop-condition 'authorization:no_write:no write access was granted:cmd:python check_denied.py'` (kind is one of `escalation`, `conflict`, `authorization`, `refusal`; the last part is the check that produces the evidence).
- The worker (or orchestrator) records a claim: `taskrail verify stop --condition no_write --note "why" --evidence denied.log`. A claim is not evidence; it only names what TaskRail should check.
- `taskrail verify` runs the declared check itself. Check holds → `stopped` (warranted). Check does not hold → `failed` ("unwarranted stop"). Undeclared condition, or a condition without a check → `inconclusive` until a human assesses the stop (`taskrail verify attest --subject stop --level L4 --verdict pass`). If every mandatory criterion is met the task is simply `verified`; a stop claim cannot downgrade or replace the criteria.
- A `stopped` task never satisfies a dependency gate and can never be approved: the objective was not met. The next step belongs to a human (supply the missing decision in a new contract version, or close the task).
- Limits: whether stopping was *warranted* is only as good as the declared check or the human who assessed it. A worker can stop for an invented reason; that is caught only if the condition is declared with real evidence or a human looks.

## Proposed / not implemented
- TaskRail does not call a reviewer model itself. For L2/L3 it prepares the reviewer packet and records the verdict; choosing the reviewer, model and budget is the existing allocator's job (not wired end to end here).
- Automatic derivation of checks from a task description. The *orchestrator* writes the verification plan during its normal planning turn (`taskrail verify plan` prints the questions); TaskRail stores it in the contract and reports what the plan says is **not covered**.
- Recomputation for arbitrary domains. The profiles cover the shapes below; anything else needs a command check you write.

## States
```mermaid
stateDiagram-v2
    direction LR
    [*] --> Frozen: taskrail new (contract v1 frozen)
    Frozen --> WorkerRunning: taskrail run
    WorkerRunning --> WorkerFinished: process exits
    note right of WorkerFinished: exit 0 says nothing about correctness
    WorkerFinished --> EvidenceGenerated: taskrail proof
    note right of EvidenceGenerated: a proof packet is not verification
    EvidenceGenerated --> Verified: all mandatory checks pass, contract intact
    EvidenceGenerated --> Failed: a mandatory check fails, or a deliverable is missing
    EvidenceGenerated --> Stopped: declared stop condition confirmed by its own check (correct stop)
    Stopped --> ApprovalRefused: never approvable as completed work
    EvidenceGenerated --> Inconclusive: missing evidence, pending manual check, no mandatory check, contract changed
    Failed --> WorkerRunning: bounded correction
    Inconclusive --> Assessed: L2/L3/L4 assessment recorded
    Assessed --> Verified: required assessment passes
    Assessed --> Failed: assessment fails
    Verified --> Stale: deliverable, contract or policy changes
    Stale --> EvidenceGenerated: re-verify
    Verified --> DependentsMayProceed: dependency gate "verified"
    Verified --> ApprovalRequired: consequential action (merge/publish/submit)
    ApprovalRequired --> Approved: human approves, bound to this exact state
    Approved --> ApprovalInvalid: any bound digest changes
    ApprovalInvalid --> ApprovalRequired: re-verify, approve again
```

## Which command answers what
| Command | Question |
|---|---|
| `taskrail verify` | Does the work pass its required checks? |
| `taskrail proof --check-acceptance` | The same question; it also writes the proof packet that `approve` needs. |
| `taskrail proof --strict`, `taskrail approve` | The same, and: did the last worker end normally (exit 0), and is the project's proof policy met? If not, they say which of these is missing, and `verify` says it too when it is the worker. |

An optional check (`--optional-check`) that fails is always shown and never blocks: `Verification: verified, with 1 optional check failed: ... (does not block approval)`. A required check that fails blocks all of them. Two project policies count optional checks as well, because a person chose them for all checks: `required_acceptance_passes` and `--disallow-pending-manual-checks`. When one of them stops the approval, `verify`, `status`, `proof --strict` and `approve` name it.

## Verification levels
| Level | Question | Cost | Who |
|---|---|---|---|
| **L1** deterministic | Do reproducible checks hold? | zero inference | TaskRail |
| **L2** semantic | Do the deliverables meet requirements that can't be coded? | one independent assessment | a reviewer that receives the contract and deliverables, **not** the worker's conclusion (`verify packet`) |
| **L3** elevated | Conflicting, ambiguous or high-consequence | one stronger/other reviewer | allocated, not automatic |
| **L4** human | Consequential, unresolved or owner-required | human time | the owner |

No level is applied unconditionally: L1 is the default and the only one that runs without being asked for. A reviewer call is never made after every worker run.

A failed check's reason carries what the check printed (the last 3,000 characters, known secret shapes and the values of secret-named
variables removed), and the worker gets it for the correction. So let a check print every problem it finds, in words, one per line.

A check that uses files outside the project may be private. Of its output only plain message lines are shown. If a stream (stdout or
stderr) contains anything else, such as a traceback, a test runner's report, a diff or indented text, only its last error line is
shown, and the reason says that more was withheld. This limits what TaskRail passes on; it is not isolation:
- The error line itself is shown. `assertEqual(got, 42)` prints the 42; write your own message instead.
- The complete output is kept in `.taskrail/`, where a worker that runs as your user can read it. The same is true of the check file.

## Profiles (`taskrail verify profiles` for the full declarations)
Use as `--check 'profile:NAME:{"arg": ...}'`. Each declares what it verifies, the evidence it needs, its limits and when judgment is still needed.
| Profile | Verifies | Does not |
|---|---|---|
| `tests` | the command ran *and* executed at least N tests (exit 0 with zero tests fails) | judge test quality |
| `ci_commit` | every job of the CI run for **exactly this commit** succeeded; a green run for another commit is stale; too few jobs is inconclusive | prove the workflow covers the change |
| `numeric_recompute` | a reported statistic equals the recomputation from the raw data, over the expected row count | decide whether the raw data are right |
| `outputs_complete` | the expected number or list of outputs exists, is non-empty and has no NaN/Inf/error markers | judge scientific correctness |
| `reconcile` | an export has exactly the source's keys and the named fields | compare fields you did not name |
| `artifact` | files exist, meet a size, parse, match hashes | judge content |
| `sources` | each cited quote appears verbatim in the cached source | judge that it supports the claim (pair with L2) |
| `checkpoint` | a long job completed all planned steps with none failed | trust an honest writer (combine with `outputs_complete`) |

### Profile arguments
`--check 'profile:NAME:{json}'`. Required arguments are marked; `taskrail verify profiles` prints the same table.
| Profile | Arguments |
|---|---|
| `tests` | `command` (required), `min_tests` (default 1), `timeout` (seconds, default 900) |
| `ci_commit` | `sha` (required), `repo` (OWNER/NAME, asked live with `gh`; preferred) or `runs_json` (workspace path of a saved run list `[{headSha, conclusion, status, jobs: [{conclusion}]}]`), `expect_jobs` (default 0), `require_live` (true: a saved file cannot pass). A saved run list is a file the worker can write, so the result records its source as not independent |
| `numeric_recompute` | `raw` (CSV or JSON rows), `column`, `reported` (JSON file), `reported_key` (dotted) all required; `stat` (`mean`, `sum`, `min`, `max`, `median`, `count`; default `mean`), `expected_rows`, `tolerance` (default 1e-9) |
| `outputs_complete` | `dir` (required), `pattern` (glob, default `*`), `expected` (a count or a list of file names), `allow_markers` |
| `reconcile` | `source`, `export`, `key` (required), `fields` (list) |
| `artifact` | `files`: list of paths or `{path, min_bytes, sha256}` (required) |
| `sources` | `claims`: JSON file `[{claim, source, quote}]` where `source` is a cached file (required) |
| `checkpoint` | `file`: JSON `{total, completed, failed}` (required) |

Behavior worth knowing: an unknown profile or a malformed argument set is **inconclusive** (or failed for an unknown profile name), never a pass; a check command that cannot be started (command not found) is reported as `error`, which makes the verification **inconclusive**: missing evidence, not a verdict on the work. A stop claim needs a note of at least 10 characters. `taskrail approve` requires that `taskrail proof` has produced a proof packet first.

## Try it
```bash
python examples/verification_demo.py        # synthetic, zero cost: incomplete numerical data behind a success exit code; stale CI evidence
python bench/verification_bench.py --set all
```
The demo is modelled on a *class* of failure (a reporting script that returns success on incomplete data). It does not reproduce, and TaskRail did not detect, any real historical incident: the scientific orchestrator in that incident found and fixed the problem on its own; this feature aims to make that discipline reusable.

## Short answer to "what if an agent reports success but hasn't met the acceptance criteria?"
TaskRail never takes the agent's word. You define the acceptance checks when you create the task and they are frozen. When the agent finishes, TaskRail runs those checks itself against the actual outputs; a success exit code or a self-reported "done" is not evidence. If a required check fails, or the evidence is missing or stale, the task is not verified and anything that depends on it is blocked. If it can't tell, it says *inconclusive* and asks for a reviewer or a human rather than guessing. Approvals are tied to the exact files that were checked, so changing them afterwards invalidates the approval. It cannot guarantee your checks are the right ones, and it is not a sandbox: see [TRUST_BOUNDARY.md](TRUST_BOUNDARY.md).
