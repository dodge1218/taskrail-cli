"""Import settled rows from isolated experiment ledgers into the shared spend ledger, idempotently.

Each imported row keeps its original id and gains `imported_from` (experiment label), so per-experiment accounting stays
recoverable while the shared ledger (which enforces daily free-tier caps) sees the true aggregate. Re-running imports nothing
twice. Reservations are not copied: only settled usage. Appends go through taskrail.ledgerio.append_line (same lock as the router).

usage: python bench/reconcile_ledgers.py SHARED_LEDGER LABEL=EXP_LEDGER [LABEL=EXP_LEDGER ...] [--dry-run]
"""
import json, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from taskrail.ledgerio import append_line  # noqa: E402


def main(argv):
    dry = "--dry-run" in argv
    argv = [a for a in argv if a != "--dry-run"]
    shared = pathlib.Path(argv[0])
    have = set()
    for l in shared.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            r = json.loads(l)
        except ValueError:
            continue
        if r.get("kind") == "settle" and r.get("id"):
            have.add(r["id"])
    total = {}
    for spec in argv[1:]:
        label, path = spec.split("=", 1)
        n = tok = 0
        for l in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
            r = json.loads(l)
            if r.get("kind") != "settle" or r.get("id") in have:
                continue
            r["imported_from"] = label
            n += 1; tok += (r.get("in") or 0) + (r.get("out") or 0)
            if not dry:
                append_line(shared, json.dumps(r))
            have.add(r["id"])
        total[label] = (n, tok)
    for k, (n, tok) in total.items():
        print(f"{k}: {n} rows, {tok:,} tokens {'(dry run)' if dry else 'imported'}")


if __name__ == "__main__":
    main(sys.argv[1:])
