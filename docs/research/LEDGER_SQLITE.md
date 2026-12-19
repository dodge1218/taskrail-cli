# Evaluation: SQLite as the authoritative spend ledger

Status: prototype (`taskrail/ledgerdb.py`, `tests/test_ledgerdb.py`). Not wired into the router. Nothing migrated.

## Why consider it
The shared JSONL ledger has two weaknesses that a lock-protected append (`ledgerio.py`) reduces but cannot remove:

| Problem | JSONL + lock | SQLite (WAL) |
|---|---|---|
| Torn / interleaved rows | prevented for writers that follow the protocol; legacy writers can still tear | impossible (the engine owns the file) |
| Check-then-spend race (two callers both see headroom) | **still possible**: `check()` reads, the append happens later | `reserve()` is one `BEGIN IMMEDIATE` transaction: read outstanding, compare, insert |
| Settle | second appended row; readers must pair rows by id | one transaction, single-use |
| Malformed history | quarantined + flagged | cannot occur for new rows; old malformed lines go to a `quarantine` table |
| Human readability / grep | excellent | needs `sqlite3` or the JSONL export |
| Foreign writers (other languages, old scripts) | trivial | each must use the DB API |

## Measured on the real ledger (copy, never the live file)
- `test_concurrent_reservations_never_oversubscribe_the_limit`: 6 processes x 10 attempts of $1 against a $10 limit: exactly 10 granted.
- `test_live_ledger_import_matches_independent_jsonl_totals`: 12,350 rows import in ~0.45 s; per-account outstanding USD equals an independent recomputation from the JSONL (free and paid).
- Import is idempotent (key = source + line number) and lossless (raw line kept; identical legacy rows are not collapsed; malformed lines quarantined).

## Risks
- WAL needs a local filesystem. Do not put the DB on a network share or in a sync folder.
- Every existing writer (Python and otherwise) must change before the DB can be authoritative; until then two ledgers exist.
- A DB file is harder to repair by hand than a text file. Mitigate with the nightly JSONL export below.

## Migration plan (no disruption to active projects)
0. **Now (done):** all writers use the one locked-append protocol; readers quarantine and flag; paid calls are blocked on unreviewed damage.
1. **Shadow:** a small importer tails `openai_spend.jsonl` into `ledger.db` (idempotent). The router keeps reading JSONL. Compare totals daily; any difference is a bug in one side.
2. **Dual-write in the router only:** `reserve()`/`settle()` in SQLite decide budgets; the router also appends the JSONL row so old tools (`usage.py`, the old runner) keep working.
3. **Flip:** once the other writers have switched (or are reduced to JSONL-export consumers), SQLite is authoritative and JSONL becomes a generated export.
Rollback at any stage = stop reading the DB; the JSONL is complete through step 2.

## Recommendation
Adopt, in this order: finish step 0 (done), run step 1 for a week, then step 2. Do **not** flip while any project still writes the JSONL directly. This also resolves the check-then-spend race, which the lock alone cannot.
