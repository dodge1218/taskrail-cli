# Compare OpenClaw with and without TaskRail

Linux with bubblewrap, Python 3, about 2.5 GB memory per run at the same time. Rules: [PREREG.md](PREREG.md).

    sh install.sh HOST COMMIT                      # once per TaskRail commit
    python3 tasks.py                               # free: checks fail on the untouched projects, pass on the reference solutions
    python3 run.py --root ~/tr-s4 --batch selftest --arms A,B --prev SHA --tasks kv --fake      # free: scripted model
    python3 run.py --root ~/tr-s4 --batch final --arms A,B,C --prev SHA --opt SHA --split heldout --reps 3 --parallel 3 --max-usd 15
    python3 report.py facts ~/tr-s4/out/final      # one line per run, no prompt text
    python3 report.py board ~/tr-s4/out/final/results.jsonl --split heldout --arms A,B,C --md board.md --json board.json     # no model

The published tables, rebuilt from the published rows (offline, no model, no account; `tests/test_openclaw_arms_tables.py` checks that they are the same):

    python3 report.py board results/runs.jsonl --split heldout --arms A,B,C --batch h10,y2,y3 --md board.md

ROOT needs `tools/node`, `tools/npm` (with `openclaw@2026.12.16`), `tools/bin/python`, and `relay_token` (the token of the spending relay, not a provider key; it never enters a sandbox).
`tap.py` records every request and passes it on. Its `bodies/` and the `runs/` folders hold prompts: keep them private. The same batch name continues where it stopped.
