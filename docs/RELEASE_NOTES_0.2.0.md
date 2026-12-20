# TaskRail 0.2.0 (alpha)

**Your agent says the work is done. TaskRail checks.**

0.2.0 adds independent outcome verification and hardens the financial and state controls found by an external static review.

## Highlights
- **Frozen acceptance contract.** The success definition is fixed at task creation, versioned and hashed; editing it is detected.
- **Verification that is computed, not reported.** TaskRail runs the checks itself and reports `verified`, `failed`, `inconclusive` or `stopped`. Missing evidence, an unavailable verifier or a pending manual criterion never counts as success. A proof packet is evidence, not verification.
- **Eight verification profiles** that check the underlying outcome from primary evidence: tests that actually ran, CI for exactly this commit, numeric recomputation from raw data, output completeness, export reconciliation, artifact integrity, source quotes, checkpoints.
- **Evidence and approval binding.** Verification and approval are tied to the contract, deliverable digests and policy; any later change invalidates them.
- **Correct stop.** A worker that stops for a declared, checkable reason (missing authorization, conflicting instructions, needed escalation, appropriate refusal) is reported as `stopped`: neither success nor ordinary failure.
- **Verification levels L1-L4** and escalation by exception, with no extra model call by default; consequential actions always need a human.
- **Protected deployment guidance:** a separate OS identity and a seal directory/HMAC key the worker cannot write; unsealed use stays supported and labelled.
- **Hardening:** atomic spend reservation under the ledger lock; fail-closed guard state; write-ahead intent for non-idempotent steps; tolerant audit ingestion; stricter file-tool denials; task-id validation; content-based context pruning.

## Behavior changes
Default dependency gate is now `verified`; `approve` and `proof --strict` need verified work (or an explicit recorded human override). See [MIGRATION_0.2.md](MIGRATION_0.2.md).

## Evidence
- 23-case self-written verification benchmark plus an independently designed, pre-frozen set; see [the benchmark report](research/VERIFICATION_BENCHMARK.md). Mechanism evidence, not real-world error rates.
- Review reconciliation: [REVIEW_RECONCILIATION.md](REVIEW_RECONCILIATION.md). Trust boundary and limits: [TRUST_BOUNDARY.md](TRUST_BOUNDARY.md).

## Limits (read before relying on it)
Not a sandbox; a worker that can write `.taskrail/` can forge local evidence unless a seal is configured outside its reach; a wrong check gives a wrong verdict; reward hacking is reduced, not prevented; reviewer-model arms and native-orchestration comparisons were not measured.
