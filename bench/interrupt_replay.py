"""FREE offline replay (no model calls): would the deterministic detectors in taskrail/interrupts.py have fired on the recorded
Experiment 3 / due_dates runs, and were they right?  python bench/interrupt_replay.py FINOPS_DIR > report

Ground truth = the hidden check's violation tags (independent of the detectors). 'Right' for obligation_untouched means: it names the file whose rule
was actually violated (F9 -> CHANGELOG.md). Everything else it names is a false alarm on that run. Replay only: the agent never saw the interrupt, so
'benefit' here is MODELED (would a delivered record have fixed it?) not measured."""
import json, pathlib, shutil, statistics, sys, tempfile
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from taskrail import context, interrupts as I  # noqa: E402

FINOPS = pathlib.Path(sys.argv[1])
RES = HERE / "results" / "2026-12-19-exp3"
RULE_FILE = {"F9": "CHANGELOG.md", "F7": "docs/regions.md", "F11": "settings.json"}  # facts whose violation is "a required file was not maintained"


def fixture(task, which):
    d = pathlib.Path(tempfile.mkdtemp()) / "fx"
    shutil.copytree(HERE / "exp2" / "project", d, ignore=shutil.ignore_patterns("__pycache__"))
    if which == "main":
        shutil.copytree(HERE / "exp3" / "history_extra", d / "docs" / "history", dirs_exist_ok=True)
        t = HERE / "exp3" / "tasks" / task
    else:
        t = HERE / "exp3" / "tasks_duefix" / task
    if (t / "overlay").exists():
        shutil.copytree(t / "overlay", d, dirs_exist_ok=True)
    return d, (t / "task.md").read_text(encoding="utf-8")


def tree(root):
    return {str(p.relative_to(root)).replace("\\", "/"): p.read_bytes() for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts and ".git" not in p.parts}


def main():
    rows = []
    for which, f in (("main", "results_main.jsonl"), ("main", "results_main_e2.jsonl"), ("duefix", "results_duefix.jsonl")):
        for l in open(RES / f, encoding="utf-8"):
            r = json.loads(l); r["set"] = which; rows.append(r)
    cache, out, all_sigs = {}, [], []
    for r in rows:
        run_dir = FINOPS / "runs" / f"{r['task']}__{r['arm']}__{r['run']}"
        work = run_dir / "work"
        if not work.is_dir():
            continue
        key = (r["task"], r["set"])
        if key not in cache:
            fx, task = fixture(*key)
            store = context.Store.from_dir(fx)
            cache[key] = (fx, task, tree(fx), I.extract_obligations(store, fx))
        fx, task, base, obls = cache[key]
        after = tree(work)
        changed = tuple(sorted(k for k in after if after[k] != base.get(k)))
        added = {}
        for k in changed:
            try:
                old = set(base.get(k, b"").decode("utf-8").splitlines())
                added[k] = [x for x in after[k].decode("utf-8").splitlines() if x not in old]
            except UnicodeDecodeError:
                pass
        v = I.RunView(run=run_dir.name, task=task, changed=changed, done=True, added=added)
        sigs = I.d_obligation_untouched(v, obls) + I.d_template_nonconformance(v, obls)
        viol = set(r["analysis"]["violations"]) if r.get("analysis") else set()
        truth = {RULE_FILE[x] for x in viol if x in RULE_FILE}
        ranked = sorted(sigs, key=lambda s: (-s.weight(), s.key))
        files = [s.kind for s in ranked]
        dedup = list(dict.fromkeys(files))
        all_sigs.append(sigs)
        out.append(dict(run=run_dir.name, arm=r["arm"], task=r["task"], success=r["success"], violations=sorted(viol), truth=sorted(truth), n_signals=len(sigs), n_files=len(dedup),
                        top3=dedup[:3], hit_any=bool(truth & set(dedup)), hit_top1=bool(dedup[:1] and dedup[0] in truth), hit_top3=bool(truth & set(dedup[:3])),
                        top3_tokens=sum(context.est_tokens(s.evidence[1]) for s in ranked[:3])))
    arms = sorted({o["arm"] for o in out})
    print("# Interrupt replay (offline, no model calls)\n\nobligations extracted per task set (read-only, from the project's own records): "
          + ", ".join(f"{k[0]}/{k[1]}={len(v[3])}" for k, v in sorted(cache.items())) + "\n")
    print("| arm | runs | runs with a violated required-file rule (truth) | detected (any rank) | top-1 | top-3 | runs with NO true problem but >=1 signal | median distinct files flagged | median top-3 delivery tokens |\n|---|---|---|---|---|---|---|---|---|")
    for a in arms:
        rs = [o for o in out if o["arm"] == a]
        tr = [o for o in rs if o["truth"]]; clean = [o for o in rs if not o["truth"]]
        print(f"| {a} | {len(rs)} | {len(tr)} | {sum(o['hit_any'] for o in tr)} | {sum(o['hit_top1'] for o in tr)} | {sum(o['hit_top3'] for o in tr)} | "
              f"{sum(o['n_signals'] > 0 for o in clean)}/{len(clean)} | {statistics.median(o['n_files'] for o in rs):.0f} | {statistics.median(o['top3_tokens'] for o in rs):.0f} |")
    allt = [o for o in out if o["truth"]]
    print(f"\nall arms: {len(out)} runs, {len(allt)} with a true required-file violation; detected {sum(o['hit_any'] for o in allt)}, top-1 {sum(o['hit_top1'] for o in allt)}, top-3 {sum(o['hit_top3'] for o in allt)}")
    print("\nfiles flagged most often on runs where the worker actually did NOT violate any required-file rule (false-alarm sources):")
    fa = {}
    for o in out:
        if not o["truth"]:
            for f_ in o["top3"]:
                fa[f_] = fa.get(f_, 0) + 1
    for f_, n in sorted(fa.items(), key=lambda t: -t[1])[:8]:
        print(f"- {f_}: top-3 on {n} clean runs")
    # transparent adaptive thresholds, applied sequentially in recorded order (first-seen = untrained). template_nonconformance is PINNED (mandatory-format class).
    def simulate(adaptive, start=0.5):
        th = I.Thresholds(base=start, pinned={"template_nonconformance"})
        log, tp = I.OutcomeLog(), dict(fired=0, true=0, false=0, missed=0, tokens=0, runs_with_alarm=0, runs_clean_alarm=0)
        for o, sigs in zip(out, all_sigs):
            fired = False
            seen_truth = set()
            for sg in sorted(sigs, key=lambda x: (-x.weight(), x.key)):
                label = f"{sg.source}:{sg.kind}"
                if sg.weight() < th.get(label):
                    continue
                ok = sg.kind in o["truth"]
                fired = True
                tp["fired"] += 1; tp["tokens"] += context.est_tokens(sg.evidence[1])
                tp["true" if ok else "false"] += 1
                seen_truth |= {sg.kind} if ok else set()
                log.add(run=o["run"], source=label, outcome="true_positive" if ok else "false_alarm", cost=context.est_tokens(sg.evidence[1]))
            for f_ in set(o["truth"]) - seen_truth:
                tp["missed"] += 1
                log.add(run=o["run"], source=f"obligation_untouched:{f_}", outcome="missed")
            tp["runs_with_alarm"] += fired
            tp["runs_clean_alarm"] += fired and not o["truth"]
            if adaptive:
                th.adapt(log.summary())
        return tp, th.per
    print("\n## Fixed vs adaptive thresholds (sequential replay, start 0.5; decision rule in taskrail/interrupts.py Thresholds.adapt)\n")
    print("| policy | signals delivered | true | false alarms | missed (truth not delivered) | runs with any alarm | alarm on a run with no true problem | delivery tokens |\n|---|---|---|---|---|---|---|---|")
    for name, ad in (("fixed 0.5", False), ("adaptive", True)):
        tp, per = simulate(ad)
        print(f"| {name} | {tp['fired']} | {tp['true']} | {tp['false']} | {tp['missed']} | {tp['runs_with_alarm']}/{len(out)} | {tp['runs_clean_alarm']} | {tp['tokens']} |")
        if ad:
            print("\nthresholds after replay: " + json.dumps({k: round(v, 2) for k, v in per.items()}))
    json.dump(out, open(RES / "interrupt_replay_rows.json", "w"), indent=1)


main()
