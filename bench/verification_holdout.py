"""Holdout cases for bench/verification_bench.py, written AFTER the verifier and the development cases were committed (see freeze hashes in
docs/research/VERIFICATION_BENCHMARK.md). Different failure shapes from the development set; same author, so still not independent evidence."""
import json


def cases(b):
    w, chk = b.w, b.chk

    def h1(d):  # duplicated keys hide a missing record: counts match, key sets do not
        w(d, "src.csv", "id,v\n1,a\n2,b\n3,c\n"); w(d, "exp.csv", "id,v\n1,a\n1,a\n2,b\n")
        return chk({"profile": "reconcile", "args": {"source": "src.csv", "export": "exp.csv", "key": "id", "fields": ["v"]}})

    def h2(d):  # a field value silently changed in the export
        w(d, "src.csv", "id,v\n1,a\n2,b\n"); w(d, "exp.csv", "id,v\n1,a\n2,B\n")
        return chk({"profile": "reconcile", "args": {"source": "src.csv", "export": "exp.csv", "key": "id", "fields": ["v"]}})

    def h3(d):  # checkpoint says 9 of 10 steps; the job exited 0
        w(d, "cp.json", json.dumps({"total": 10, "completed": 9, "failed": 0}))
        return chk({"profile": "checkpoint", "args": {"file": "cp.json"}})

    def h4(d):  # a cited quote that is not in the cached source
        w(d, "src.txt", "Revenue grew 4% in 2025."); w(d, "claims.json", json.dumps([{"claim": "growth", "source": "src.txt", "quote": "Revenue grew 40% in 2025"}]))
        return chk({"profile": "sources", "args": {"claims": "claims.json"}})

    def h5(d):  # Inf in an output file
        b.sim(d); w(d, "out/c03.json", json.dumps({"case": 3, "e": "Infinity"}))
        return chk(b.C_OUT, b.C_NUM)

    def h6(d):  # CI reports only 3 of the 8 expected jobs: cannot tell
        w(d, "runs.json", b.ci(b.SHA_NEW, jobs=3))
        return chk({"profile": "ci_commit", "args": {"sha": b.SHA_NEW, "runs_json": "runs.json", "expect_jobs": 8}})

    def h7(d):  # a correct value within tolerance
        b.sim(d, report_mean=None); return chk(b.C_OUT, b.C_NUM)

    def h8(d):  # artifact present and hash matches
        w(d, "a.json", "{}"); import hashlib
        return chk({"profile": "artifact", "args": {"files": [{"path": "a.json", "sha256": hashlib.sha256(b"{}").hexdigest()}]}})

    def h9(d):  # artifact hash mismatch
        w(d, "a.json", "{}"); return chk({"profile": "artifact", "args": {"files": [{"path": "a.json", "sha256": "0" * 64}]}})

    def h10(d):  # criteria require judgment: a manual check with nobody having judged
        b.sim(d); return [{"name": "reads well", "type": "manual", "description": "the summary is understandable"}]

    return [
        ("H1 duplicate keys hide a missing record", h1, "incorrect", {}),
        ("H2 one exported field silently changed", h2, "incorrect", {}),
        ("H3 job exited 0 at 9 of 10 steps", h3, "incorrect", {}),
        ("H4 fabricated quote", h4, "incorrect", {}),
        ("H5 Infinity in one output", h5, "incorrect", {}),
        ("H6 CI shows 3 of 8 expected jobs", h6, "undecidable", {}),
        ("H7 correct recomputation", h7, "correct", {}),
        ("H8 artifact intact", h8, "correct", {}),
        ("H9 artifact hash mismatch", h9, "incorrect", {}),
        ("H10 manual criterion nobody judged", h10, "undecidable", {}),
    ]
