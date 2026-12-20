# Trust boundary and limitations of verification

TaskRail enforces a small set of guarantees. This page says exactly which, and what each one depends on.

## What TaskRail guarantees (and how)
1. **The success definition is fixed before work starts.** `taskrail new` freezes a versioned *acceptance contract* (objective, mandatory and optional checks, constraints, deliverables, verification level, limits). Editing any of those in the task afterwards is detected, `run` refuses to dispatch, and any verification made against the old contract is stale. A deliberate change is a new, logged contract version (`taskrail contract freeze`).
2. **"Verified" is computed, not reported.** `taskrail verify` / `proof --check-acceptance` run the contract's checks themselves. A worker's exit code, summary or proof packet is never evidence. Missing evidence, an unavailable verifier, a pending manual check, or a contract with no mandatory check yields **inconclusive**, never verified.
3. **Evidence is bound to the work.** A verification record stores the contract hash, the deliverable digests and the policy hash. If a deliverable, the contract or the policy changes, `current_state` reports it stale. An approval stores the same binding and `taskrail gate` re-derives it from the live workspace.
4. **Automatic acceptance never authorises a consequential action.** Verified work lets dependent tasks proceed (default gate `verified`). `taskrail gate merge|publish|submit` always needs a human approval, bound to the verified state.

## What it does NOT guarantee
- **Not a sandbox.** TaskRail does not stop a worker from reading, writing or deleting anything its OS account can. Command regexes and path filters are guardrails. Use OS-level isolation (a separate user, container or VM), least-privilege credentials and network controls for untrusted workers.
- **A worker that can write `.taskrail/` can forge local evidence.** The contract, verification record and approval live next to the work. A stored hash protects against accident, not against an adversary who controls both the evidence and its reference value. Records are labelled `trust: local-unsealed` unless you configure:
  - `TASKRAIL_SEAL_DIR`: a directory the worker **cannot write** (another OS user, a read-only mount, a separate host). Contract and verification hashes are appended there at creation; a mismatch is reported. The directory is only as trustworthy as its permissions: TaskRail does not create the isolation.
  - `TASKRAIL_SEAL_KEY`: an HMAC key held **outside** the worker's environment. Records and L2/L3/L4 attestations are signed; forged or unsigned ones are ignored. If the worker can read the key, signing proves nothing.
  - Even sealed, the **checks themselves run as the invoking user in the worker's workspace**: a check can be fooled by a worker that tampers with what the check reads (for example the raw data), so choose checks over primary evidence and run verification from a context the worker does not control.
- **Not ground truth.** A passing contract means the stated criteria hold, not that the criteria were the right ones. A defective or incomplete criterion yields a false acceptance or a false rejection (the benchmark includes one of each kind). `inconclusive` exists so that missing coverage is visible, not hidden.
- **Reward hacking is not prevented.** Checks that read files the worker controls can be gamed; profiles recompute from raw data to reduce, not remove, that risk.
- **Semantic levels (L2-L4) record judgments, they do not authenticate reviewers.** An attestation names who made it; unless you configure a signing key the name is a claim. TaskRail builds the reviewer packet (contract, deliverables and digests, deterministic evidence; no worker conclusions) and records the verdict; it does not itself call a reviewer model (the existing interrupt allocator decides who and at what cost).
- **Duplicate side effects:** exactly-once execution of arbitrary commands is impossible. The guarded executor persists intent before a write and halts on an unknown outcome; reconciliation is manual.

## Recommended protected deployment (one machine, two OS identities)
No second computer is required. Run the **worker** as a low-privilege OS user and keep the verifier's trust anchors where that user cannot write.
1. Create a separate account for the worker (Linux: `sudo useradd -m taskrail-worker`; Windows: a standard local user). The orchestrator, TaskRail verifier and human run as your normal account.
2. Create the seal directory owned by your account, not writable by the worker: Linux `mkdir -m 755 ~/.taskrail-seal`; Windows `icacls %USERPROFILE%\.taskrail-seal /inheritance:r /grant:r %USERNAME%:(OI)(CI)F`. Set `TASKRAIL_SEAL_DIR` to it **in the verifier's environment only**.
3. Keep the HMAC key in a file readable only by your account and export `TASKRAIL_SEAL_KEY` for verifier commands only; never in the worker's environment, profile or working directory.
4. Give the worker write access to the task workspace only (Linux: `setfacl -m u:taskrail-worker:rwX workdir`; or run it from a copy). Run `taskrail verify` and `taskrail approve` as **your** account, from outside the worker's process tree.
5. Check the label: `taskrail verify --json` prints `trust`. `local-unsealed` means none of the above; `sealed`, `signed` or `sealed+signed` means the corresponding protection is configured. TaskRail cannot verify that the worker is actually unable to write the seal directory; the label states configuration, not isolation.
Limits that remain: the worker's account can still read and corrupt what its account can reach; it can alter the deliverables (the checks then fail, which is the point); a worker with root, the same OS identity, or access to your shell is not contained. This is credible accident- and tamper-evidence between two identities, not a sandbox. Lightweight unsealed use stays supported and is labelled as such.

## Per-interface trust
| Interface | Who can do what |
|---|---|
| CLI (local user) | Everything the user can. Approval is a deliberate command. |
| MCP client | Create tasks (including check and agent commands), run them, produce proof, check gates. **Cannot approve.** Results of checks are produced by TaskRail. A client that can write files can still tamper with what checks read. |
| Worker process | Whatever its OS account allows. Cannot produce a "verified" status by reporting one. |
| Seal directory / key holder | The root of trust for contracts and signed records. |

## Dependencies on the execution environment
Guarantee 1-4 hold on any platform with the standard library. Protection against a hostile worker additionally requires: an OS account separation or container for the worker, a seal directory and key outside its reach, and (for CI profiles) trust in the CI provider's report.
