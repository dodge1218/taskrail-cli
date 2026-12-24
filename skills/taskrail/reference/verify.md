# Verify deterministically

- Accept a result only on a command that exits 0, such as tests, a type check, a build, a schema check or `diff`
  against an expected file.
- Do not spend a model call to re-check something a command can prove.
- Use an AI review only for what no command can check, such as wording or design judgement.
  - Measured: paying a model to review added 23-59% to workflow cost, with no gain in success.
- Record the command and its exit code. That record is the evidence.
- A check that would also pass without the change proves nothing. Use the `discriminating` profile: it runs the command
  on a temporary copy with the deliverable files at the baseline commit, then on the change.
  - Verdicts: `verified` (fails before, passes after), `non_discriminating` (passes both), `regression`, `not_fixed`,
    `no_change`, `inconclusive`. For refactors, `expect_baseline: "any"` gives `preserved`.
  - Cost: one extra run of the check, no model calls.
