#!/usr/bin/env python3
"""Zero-inference replay of context-retention policies on frozen fixtures (no model is called, nothing is spent).

Arms (what is replayed is the DETERMINISTIC context assembly only; model-initiated recall/escalation is not modelled):
  A  Exp3 incremental delivery (existing code: group_steps + context.assemble, 6000-token delta per group, append-only)
  B  A's deliveries then ContextClaw-style pruning: a delivered file-read older than one turn (group) is cut to its first 100 + last 100 chars
  C  A's deliveries + protected obligation ledger (every normative sentence of every ACTIVE record, with source refs) + catalog, no pruning of protected items
  V  verification-directed recovery layered on any arm: the text a FAILED acceptance check prints is used as a query against the archive/ledger

Measured per task: obligation surfaced (lenient: any normative sentence of the planted rule is visible; strict: every sentence of it is visible),
rule recoverable by a pointer, context tokens at the end, cache-prefix tokens rewritten (B only; modelled), ledger entries that belong to no required
fact (irrelevant constraints surfaced) and planted misleading constraints surfaced. Retention is NOT compliance: whether a model obeys a rule it can see
needs model calls and is not measured here.

    python bench/protected_replay.py --set dev|unseen [--json OUT]
"""
from __future__ import annotations

import argparse, atexit, json, pathlib, re, shutil, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from taskrail import bounded, context, protected  # noqa: E402

TASK_FACTS = {"late_fee": ["G1", "F1", "F9"], "credit_note": ["G2", "F9"], "export_json": ["G3", "F10", "F9"], "swiss_region": ["G4", "F2", "F7", "F11", "F9"],
              "proration": ["G5", "F1", "F9"]}


def load_dev():
    sys.path.insert(0, str(HERE / "exp2"))
    sys.path.insert(0, str(HERE / "exp3"))
    import facts as f2, facts3 as f3
    facts = {**f2.FACTS, **f3.FACTS}
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pr-dev-"))
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    shutil.copytree(HERE / "exp2" / "project", tmp / "p")
    shutil.copytree(HERE / "exp3" / "history_extra", tmp / "p" / "docs" / "history", dirs_exist_ok=True)
    tasks = []
    for name, fids in TASK_FACTS.items():
        td = HERE / "exp3" / "tasks" / name
        msgs = failure_messages(td / "check.py", HERE / "exp3" / "tasks" / "check_lib.py", name)
        tasks.append({"name": name, "text": (td / "task.md").read_text(encoding="utf-8"), "solution": td / "solution",
                      "required": {fid: {"doc": facts[fid][0], "text": facts[fid][1]} for fid in fids},
                      "fail_msg": {fid: msgs.get(fid, "") for fid in fids}, "misleading": {}})
    return tmp / "p", tasks


def failure_messages(check, lib, word):
    """What a FAILED acceptance check prints for each broken rule, with the harness-internal fact id removed (a real check would not print it)."""
    out = {}
    for src in (check, lib):
        t = pathlib.Path(src).read_text(encoding="utf-8")
        for m in re.finditer(r"""\.bad\(\s*"(?P<id>[FG]\d+)"\s*,\s*f?(?P<q>["'])(?P<msg>.*?)(?P=q)\s*[,)]""", t):
            msg = re.sub(r"\{[^}]*\}", word, m.group("msg"))
            out.setdefault(m.group("id"), msg)
    return out


def sentences_of(text):
    return [s.strip() for s in protected.SENT_SPLIT.split(text) if len(s.strip()) >= 12]


def visible(fact_text, haystack):
    ss = sentences_of(fact_text)
    norm = [s for s in ss if protected.NORMATIVE.search(s)] or ss
    hay = re.sub(r"\s+", " ", haystack)
    hit = lambda s: re.sub(r"\s+", " ", s)[:70] in hay  # noqa: E731
    return any(hit(s) for s in norm), all(hit(s) for s in norm)


def bookends(text, n=200):
    return text if len(text) <= n else text[: n // 2] + " ... " + text[-n // 2:]


def deliveries(store, root, task):
    """Replay Exp3's incremental delivery: groups of steps, each with a 6000-token delta of records not shown before."""
    goal, steps = bounded.split_task(task["text"])
    if not steps:
        steps = [task["text"]]
    groups = bounded.group_steps(store, steps)
    touched = {p.name for p in task["solution"].rglob("*.py")} if task["solution"].exists() else set()
    seen, out = set(), []
    for gi, g in enumerate(groups):
        q = " ".join(steps[i] for i in g) + " " + " ".join(bounded.working_set_terms(task["solution"], touched))
        body, shown, _ = context.assemble(store, q, bounded.DELTA_BUDGET, seen=seen)
        seen.update(shown)
        out.append({"group": gi, "chunks": [store.chunks[c] for c in shown]})
    return out, steps


def evaluate(root, tasks, k_recover=3):
    store = context.Store.from_dir(root)
    full_tokens = store.total_tokens()
    t0 = time.perf_counter()
    entries, pointers = protected.obligation_ledger(store)
    ledger = protected.render_ledger(entries, pointers)
    ledger_ms = (time.perf_counter() - t0) * 1000
    catalog = "\n".join(f"- {d}: {cs[0].heading[:80]}" for d, cs in sorted(store.by_doc.items()))
    led_chunks = [context.Chunk(path=f"ledger/{e['ref']}", doc=e["ref"], heading=e["ref"], text=e["text"]) for e in entries]
    led_store = context.Store(led_chunks)
    res = {"corpus": {"records": len(store.by_doc), "history_tokens": full_tokens, "ledger_entries": len(entries), "ledger_tokens": context.est_tokens(ledger),
                      "catalog_tokens": context.est_tokens(catalog), "inactive_records": len(pointers), "ledger_build_ms": round(ledger_ms, 1)}, "tasks": []}
    for task in tasks:
        dl, steps = deliveries(store, root, task)
        a_text = "\n\n".join(c.text for g in dl for c in g["chunks"])
        # B: each group's chunks are full only during their own group; afterwards bookends (first 100 + last 100 chars)
        b_parts, rewrites = [], 0
        for gi, g in enumerate(dl):
            for c in g["chunks"]:
                b_parts.append((gi, c.text))
        last = len(dl) - 1
        b_text = "\n\n".join(t if gi == last else bookends(t) for gi, t in b_parts)
        for gi in range(1, len(dl)):  # at the start of group gi every chunk of groups < gi-1 changes (older than one turn)
            idx = [i for i, (g, _) in enumerate(b_parts) if g < gi - 0 and g <= gi - 1]
            changed = [i for i in idx if g_len(b_parts, i) > 200 and b_parts[i][0] == gi - 1]
            if changed:
                start = min(changed)
                rewrites += sum(context.est_tokens(t) for g, t in b_parts[start:] if g <= gi)
        c_text = ledger + "\n\n" + catalog + "\n\n" + a_text
        # D: A + the ledger sentences retrieved for each group (BM25 over SENTENCES, 1500-token delta per group): small, but retrieval can miss
        lseen, d_parts = set(), []
        goal, gsteps = bounded.split_task(task["text"])
        gsteps = gsteps or [task["text"]]
        for g in bounded.group_steps(store, gsteps):
            q = " ".join(gsteps[i] for i in g)
            body, shown, _ = context.assemble(led_store, q, 1500, seen=lseen, expand=False, k=12)
            lseen.update(shown)
            d_parts.append(body)
        d_text = a_text + "\n\n" + "\n\n".join(d_parts)
        # V: verification-directed recovery on D: every rule that is still not visible is looked up with the text its FAILED acceptance check prints
        v_extra = []
        for fid, f in task["required"].items():
            if not visible(f["text"], d_text)[0] and task["fail_msg"].get(fid):
                v_extra += [c.text for c in led_store.search(task["fail_msg"][fid], k=3)]
        v_text = d_text + "\n\n" + "\n".join(v_extra)
        rec = {"task": task["name"], "obligations": len(task["required"]), "arms": {}}
        required_refs = {v["doc"] for v in task["required"].values()}
        for arm, text in (("A", a_text), ("B", b_text), ("C", c_text), ("D", d_text), ("V", v_text)):
            lenient = strict = 0
            per = {}
            for fid, f in task["required"].items():
                l, s = visible(f["text"], text)
                lenient += l
                strict += s
                per[fid] = {"surfaced": l, "full": s}
            for fid, f in task["required"].items():
                q = task["fail_msg"].get(fid) or ""
                hits = {c.doc for c in store.search(q, k=k_recover)} if q else set()
                led = [e["ref"] for e in sorted(entries, key=lambda e: -len(set(context.tokens(q)) & set(context.tokens(e["text"]))))[:k_recover]] if q else []
                per[fid]["recover_bm25"] = f["doc"] in hits
                per[fid]["recover_ledger"] = f["doc"] in led
                per[fid]["recover_any"] = f["doc"] in hits or f["doc"] in led
            n = len(task["required"])
            rec["arms"][arm] = {"surfaced": lenient / n, "fully_visible": strict / n, "context_tokens": context.est_tokens(text) + context.est_tokens(task["text"]),
                                "per_fact": per}
        rec["arms"]["B"]["cache_prefix_tokens_rewritten_modelled"] = rewrites
        led_irrelevant = [e for e in entries if e["ref"] not in required_refs]
        mis = {m for m in task.get("misleading", {})}
        rec["ledger_irrelevant_entries"] = len(led_irrelevant)
        rec["ledger_irrelevant_tokens"] = context.est_tokens(render := protected.render_ledger(led_irrelevant))
        rec["misleading_surfaced"] = sum(1 for e in entries if e["ref"] in mis)
        rec["misleading_planted"] = len(mis)
        del render
        res["tasks"].append(rec)
    return res


def g_len(parts, i):
    return len(parts[i][1])


def summarize(res):
    L = []
    c = res["corpus"]
    L.append(f"corpus: {c['records']} records, ~{c['history_tokens']:,} history tokens; ledger {c['ledger_entries']} sentences ~{c['ledger_tokens']:,} tokens "
             f"(+catalog ~{c['catalog_tokens']:,}); inactive records excluded: {c['inactive_records']}; ledger build {c['ledger_build_ms']} ms; additional inference calls: 0")
    L.append("| task | obligations | arm | surfaced | fully visible | recoverable by failed-check query (bm25 / ledger / either) | context tokens |")
    L.append("|---|---:|---|---:|---:|---|---:|")
    tot = {a: [0, 0, 0, 0] for a in "ABCDV"}
    for t in res["tasks"]:
        for arm in "ABCDV":
            r = t["arms"][arm]
            pf = r["per_fact"]
            n = len(pf)
            rb = sum(v["recover_bm25"] for v in pf.values())
            rl = sum(v["recover_ledger"] for v in pf.values())
            ra = sum(v["recover_any"] for v in pf.values())
            L.append(f"| {t['task']} | {t['obligations']} | {arm} | {r['surfaced']:.2f} | {r['fully_visible']:.2f} | {rb}/{n} / {rl}/{n} / {ra}/{n} | {r['context_tokens']:,} |")
            tot[arm][0] += sum(v["surfaced"] for v in pf.values())
            tot[arm][1] += sum(v["full"] for v in pf.values())
            tot[arm][2] += n
            tot[arm][3] += r["context_tokens"]
    L.append("")
    for arm in "ABCDV":
        s, f, n, tk = tot[arm]
        L.append(f"{arm}: surfaced {s}/{n} = {s / n:.0%}; fully visible {f}/{n} = {f / n:.0%}; mean context {tk // len(res['tasks']):,} tokens")
    L.append(f"irrelevant ledger entries per task (constraints surfaced that belong to no required rule): {[t['ledger_irrelevant_entries'] for t in res['tasks']]}")
    if any(t["misleading_planted"] for t in res["tasks"]):
        L.append("misleading constraints surfaced / planted: " + ", ".join(f"{t['task']} {t['misleading_surfaced']}/{t['misleading_planted']}" for t in res["tasks"]))
    return "\n".join(L)


def load_unseen():
    sys.path.insert(0, str(HERE / "protected"))
    import make_unseen
    return make_unseen.load()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["dev", "unseen"], default="dev")
    ap.add_argument("--json")
    a = ap.parse_args()
    root, tasks = load_dev() if a.set == "dev" else load_unseen()
    res = evaluate(root, tasks)
    print(summarize(res))
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8")
