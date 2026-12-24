# Experiment design and report fields

## Per opportunity

The report gives, for each opportunity:

- **Evidence**, labelled:
  - OBSERVED: in the records;
  - ESTIMATED: computed under stated assumptions;
  - HYPOTHESIZED: plausible but unmeasured;
  - VERIFIED: established by a controlled comparison.
- **Current spend** and **addressable spend.** Addressable spend is an upper bound.
- **An estimated saving,** only where it is computed, such as the cache-retention replay.
- **The intervention** and the capability it uses.
- **Confidence, effort, quality risk and security risk.**
- **Overlaps.** Never add up overlapping amounts.

Ranking = (saving, or else addressable spend) × evidence weight × confidence × ease. The weights are in
`scripts/assess.py` `rank()`.

## Every experiment states

| Field | What to state |
|---|---|
| Baseline | Current setup on comparable work |
| Intervention | One change |
| Workload | Same kind and amount of work; same model, provider and effort |
| Acceptance | The same tests or checks in both arms |
| Budget | No paid runs beyond normal work without explicit approval |
| Quality | Success, escaped defects and human interventions |
| Cost | `assess.py` over each period, plus the provider bill where available |
| Rollback | Revert the one change |

An improvement counts only when it is measured. A plausible-sounding intervention is not a result.

## Before and after

```
python scripts/assess.py --discover --period 7d --receipt before.json   # baseline
# ... one week with the change ...
python scripts/assess.py --discover --period 7d --receipt after.json
```

Compare `usd_modeled`, the per-boundary accounting, and the outcomes the user recorded. The receipts hold aggregates
only, so they can later support lifetime-savings accounting.
