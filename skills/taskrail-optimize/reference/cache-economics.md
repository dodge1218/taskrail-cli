# Cache economics, long sessions and multiple projects

## What the report measures

The script reconstructs each session's request timeline from usage records:

- fresh input, cache reads, and cache writes (5-minute and 1-hour) per call;
- context size per call;
- idle gaps between calls;
- prefix rebuilds after an idle gap.

## Reading the numbers

- **A high cache-hit share is not "good" by itself.** At 98% cache hits, every call still re-reads the whole context
  at the cache-read price. With hundreds of calls this is often the largest cost.
- **A smaller rebuilt context can cost more** if it throws away a warm cache:
  - Anthropic charges 1.25x input to write a 5-minute entry and 2x for a 1-hour entry.
  - A read costs about 0.1x.
- **The retention replay** re-prices your own request intervals under all-5-minute and all-1-hour retention.
  - It is an ESTIMATE: it assumes the same calls would have happened.
  - It only matters where your runtime exposes the setting. TaskRail does not control provider caches.
- **Cache lifetime is not processing time.** Retention changes what a re-read costs. It does not change how much
  context is re-read.

## Interventions, in order of evidence

1. **Separate independent projects into separate sessions.** This is native practice and needs no TaskRail.
   - Keep shared facts in one short reference file that each session reads.
   - Measure USD per completed task before and after.
2. **Start a fresh session per phase,** with a written handoff of decisions, open items and acceptance checks.
3. **Use bounded-context workers for well-specified steps.**
   - Evidence: VALIDATED only on our synthetic benchmark (`docs/SCOREBOARD.md`).
   - Its latest repeat, long context vs bounded workers, 60 pairs: 38% lower list USD, but fewer passes (43 against
     50 of 60).
4. **Choose cache retention** only where the replay shows a clear gain and your runtime allows it.

## Experiment: long context vs partitioned sessions

| Field | Design |
|---|---|
| Baseline | Your current long session for one project phase |
| Intervention | The next comparable phase in a fresh session, plus a reference file |
| Measure | USD per completed task (rerun `assess.py --period` over each phase); task success by your checks |
| Rollback | Continue in the old session |
