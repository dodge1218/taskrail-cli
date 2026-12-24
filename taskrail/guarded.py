"""Per-task guarded execution: run a model-authored plan of literal shell steps without a model request between steps.

Idea credit: HarnessMinusMinus (Jiang, Xu, Gao, Zhao; Microsoft Research Asia / Tsinghua; arXiv:2610.32813, Apache-2.0)
introduced guarded decision reuse and certified callback substitution for agent harnesses. No code was copied from it; this is
a clean Python implementation of the same idea with different semantics (multi-step conditional DAGs, state-diff safety,
per-task state only). Credit is also kept in NOTICE.

What happens: the model submits one plan (steps with literal commands, guards on each result, dependencies and optional
conditions). The rail checks the whole plan BEFORE running anything, then runs it step by step. On the first failed guard,
unexpected state change, stale input, duplicate side effect or exhausted budget, execution stops and the model gets the
receipts back. Nothing is retried automatically. Every step writes a certificate line.

Safety, enforced in code:
  - parity: a step may only do what the native `run` tool may do (same denylist, same cwd confinement, same timeout); a
    stricter approval list sends dangerous commands back to the model as direct tool calls
  - state: the work tree is hashed before and after; a step declared `pure` that changes any file halts the plan and taints
    that command for the rest of the task
  - staleness: `reads` paths must still match the hash the model last observed, else the plan halts
  - duplicate side effects: a `write` step whose exact command already ran in this task is refused unless `idempotent`
  - no retries: a plan identical to one that already halted, with an unchanged tree, is refused
  - budget: step, time and per-task step caps; plan authoring is an ordinary budgeted model call
"""
from __future__ import annotations

import concurrent.futures as cf
import contextlib
import hashlib
import json
import os
import pathlib
import re
import time

GUARD_KEYS = {"return_code", "stdout_contains", "stdout_not_contains", "stdout_equals", "stderr_empty"}
EFFECTS = {"pure", "write"}
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules", ".taskrail", ".mypy_cache"}
APPROVAL = re.compile(
    r"git\s+(push|reset\s+--hard|clean|checkout\s+--|branch\s+-D|rebase|commit)|\brm\s+-\w*r|\bsudo\b|npm\s+publish|"
    r"pip\s+install|\bcurl\b|\bwget\b|\bssh\b|\bscp\b|docker|\bkill\b|Remove-Item|chmod|chown|\bmv\s+/|>\s*/", re.I)


def sha(b) -> str:
    return hashlib.sha256(b if isinstance(b, bytes) else str(b).encode("utf-8", "replace")).hexdigest()


class Policy:
    def __init__(self, deny=None, approval=APPROVAL, max_steps=12, max_step_s=120, max_plan_s=600,
                 max_steps_per_task=60, snapshot_limit=5000, out_chars=2500, path_ok=None):
        self.deny, self.approval = deny, approval
        self.max_steps, self.max_step_s, self.max_plan_s = max_steps, max_step_s, max_plan_s
        self.max_steps_per_task, self.snapshot_limit, self.out_chars = max_steps_per_task, snapshot_limit, out_chars
        self.path_ok = path_ok


class TaskState:
    """Everything that must persist between plans of ONE task. Never shared across tasks."""

    def __init__(self, path=None):
        self.path = pathlib.Path(path) if path else None
        self.d = dict(observed={}, write_done=[], intent=[], failed_plans={}, pure_cache={}, evidence_seen={}, tainted=[], steps_total=0,
                      plans=0)
        self.corrupt = None  # set when persisted state exists but cannot be trusted: the executor then refuses (fail closed)
        self.d.update(self._load())
        self.d["intent"] = []  # read without the lock, so another session may be in the middle of a step; exclusive() reads them safely

    def _load(self):
        """What is on disk, or {}; sets `corrupt` when it is there but cannot be trusted."""
        if self.path and self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(loaded, dict) or not all(isinstance(loaded.get(k, self.d[k]), type(self.d[k])) for k in self.d) or not self._sound(loaded):
                    raise ValueError("unexpected shape")
                return loaded
            except Exception as exc:
                # silently starting from empty state would reset step budgets, dedupe records and failed-plan memory
                self.corrupt = f"{type(exc).__name__}: {str(exc)[:80]}"
        return {}

    @staticmethod
    def _sound(d):
        return (all(d.get(k, 0) >= 0 for k in ("steps_total", "plans")) and all(isinstance(x, str) for k in ("write_done", "intent", "tainted") for x in d.get(k, []))
                and isinstance(d.get("write_failed", {}), dict) and all(isinstance(x, dict) and isinstance(x.get("rc"), int) and isinstance(x.get("out"), str) for x in d.get("pure_cache", {}).values())
                and all(isinstance(x, int) for x in d.get("evidence_seen", {}).values()))

    def _merge(self, disk):
        """Add what other sessions saved. Never the other way round: the file can be written by the worker, so nothing this session has
        counted, completed or refused is given up because the file no longer says so."""
        mine = self.d
        for k in ("steps_total", "plans"):
            mine[k] = max(mine[k], disk.get(k, 0))
        for k in ("write_done", "intent", "tainted"):
            mine[k] += [x for x in disk.get(k, []) if x not in mine[k]]
        for k in ("failed_plans", "pure_cache", "evidence_seen", "write_failed"):
            if isinstance(disk.get(k), dict):
                mine[k] = {**disk[k], **mine.get(k, {})}
        mine["observed"] = {**disk.get("observed", {}), **mine["observed"]}

    @contextlib.contextmanager
    def exclusive(self, timeout=30.0):
        """Hold this state for one plan: other processes on the same file wait, and what they saved is merged first, so a write step one
        of them completed is known here. Yields False when the state stays busy."""
        if not self.path:
            yield True
            return
        from .ledgerio import file_lock
        with file_lock(self.path, timeout) as held:
            if held:
                self._merge(self._load())
            yield held

    def save(self):
        if self.path and not self.corrupt:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(self.d), encoding="utf-8")
            os.replace(tmp, self.path)  # atomic: an interrupted save leaves the previous complete state

    def observe(self, root, rel):
        """Record that the model has seen (or authored) this file in its present state."""
        try:
            h = hashlib.sha256()
            with open(pathlib.Path(root) / rel, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):  # in pieces: a capped read of a huge file must not load it whole here
                    h.update(chunk)
            self.d["observed"][rel] = h.hexdigest()
        except OSError:
            self.d["observed"].pop(rel, None)


def snapshot(root, limit=5000):
    snap, n = {}, 0
    root = str(root)
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            n += 1
            if n > limit:
                return None
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p)
                snap[os.path.relpath(p, root).replace("\\", "/")] = (st.st_size, sha(pathlib.Path(p).read_bytes()) if st.st_size < 2_000_000 else str(st.st_mtime_ns))
            except OSError:
                pass
    return snap


def _fp(snap):
    """State fingerprint. An unsnapshotted tree (over snapshot_limit) is UNKNOWN state: it gets a fresh value every time, so
    it can never match a cached result or a recorded failure (issue #4 item 3; it used to be one constant for every state)."""
    if snap is None:
        import uuid
        return "unknown:" + uuid.uuid4().hex
    return sha(json.dumps(sorted(snap.items())))


def _changed(a, b):
    """Files that differ, or None when either side is unknown (tree too large to snapshot): unknown is not a change."""
    if a is None or b is None:
        return None
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def validate(plan, policy: Policy, state: TaskState | None = None):
    """Return a list of reasons the WHOLE plan is refused. Empty list = acceptable. Runs before any step executes."""
    errs = []
    steps = plan.get("steps") if isinstance(plan, dict) else None
    if not isinstance(steps, list) or not steps:
        return ["plan must be an object with a non-empty 'steps' list"]
    if len(steps) > policy.max_steps:
        errs.append(f"too many steps ({len(steps)} > {policy.max_steps})")
    ids = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            errs.append(f"step {i}: not an object")
            continue
        sid = s.get("id")
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", sid or ""):
            errs.append(f"step {i}: id must match [A-Za-z0-9_-]{{1,32}}")
            continue
        if sid in ids:
            errs.append(f"duplicate step id {sid}")
        ids.append(sid)
        cmd = s.get("cmd")
        if not isinstance(cmd, str) or not cmd.strip() or len(cmd) > 2000 or "\x00" in cmd:
            errs.append(f"{sid}: cmd must be a non-empty literal string of at most 2000 chars")
            continue
        if policy.deny and policy.deny.search(cmd):
            errs.append(f"{sid}: DENIED by policy")
        if policy.approval and policy.approval.search(cmd):
            errs.append(f"{sid}: needs approval; issue it as a direct tool call, not in a plan")
        if state and cmd in state.d["tainted"]:
            errs.append(f"{sid}: this command changed files while declared pure; declare effect=write")
        if s.get("effect", "write") not in EFFECTS:
            errs.append(f"{sid}: effect must be pure or write")
        g = s.get("guard", {"return_code": 0})
        if not isinstance(g, dict) or not g or set(g) - GUARD_KEYS:
            errs.append(f"{sid}: guard keys must be a non-empty subset of {sorted(GUARD_KEYS)}")
        elif "return_code" in g and not isinstance(g["return_code"], int):
            errs.append(f"{sid}: return_code must be an integer")
        elif any(k != "return_code" and k != "stderr_empty" and not (isinstance(v, str) and v) for k, v in g.items()):
            errs.append(f"{sid}: text guards need a non-empty literal string")
        if s.get("on_fail", "halt") not in ("halt", "continue"):
            errs.append(f"{sid}: on_fail must be halt or continue")
        for key in ("reads", "writes"):
            for p in s.get(key, []) or []:
                if not isinstance(p, str) or (policy.path_ok and not policy.path_ok(p)):
                    errs.append(f"{sid}: {key} path {p!r} not allowed")
        for d in s.get("after", []) or []:
            if d not in ids and d not in [x.get("id") for x in steps if isinstance(x, dict)]:
                errs.append(f"{sid}: unknown dependency {d}")
        w = s.get("when")
        if w is not None and (not isinstance(w, dict) or w.get("outcome") not in ("pass", "fail")
                              or w.get("step") not in [x.get("id") for x in steps if isinstance(x, dict)]):
            errs.append(f"{sid}: when must be {{step, outcome: pass|fail}} naming a step of this plan")
    if not errs:
        try:
            _levels(steps)
        except ValueError as ex:
            errs.append(str(ex))
    return errs


def _levels(steps):
    by = {s["id"]: s for s in steps}
    lv: dict[str, int] = {}

    def depth(i, seen=()):
        if i in seen:
            raise ValueError(f"dependency cycle through {i}")
        if i not in lv:
            deps = list(by[i].get("after") or []) + ([by[i]["when"]["step"]] if by[i].get("when") else [])
            lv[i] = 1 + max([depth(d, seen + (i,)) for d in deps], default=-1)
        return lv[i]

    for s in steps:
        depth(s["id"])
    out: dict[int, list] = {}
    for s in steps:
        out.setdefault(lv[s["id"]], []).append(s)
    return [out[k] for k in sorted(out)]


def _guard(g, rc, out, err):
    ok = True
    for k, v in g.items():
        if k == "return_code":
            ok &= rc == v
        elif k == "stdout_contains":
            ok &= v in out
        elif k == "stdout_not_contains":
            ok &= v not in out
        elif k == "stdout_equals":
            ok &= out.strip() == v.strip()
        elif k == "stderr_empty":
            ok &= (err.strip() == "") == bool(v)
    return bool(ok)


def run_plan(plan, *, root, exec_fn, policy: Policy, state: TaskState, cert_path=None, evidence_refs=False, clock=time.monotonic):
    """Execute `plan` while holding the task's persisted state (see _run_plan); refused when another process keeps it busy."""
    with state.exclusive() as held:
        if not held:
            why = f"another plan is using this task's state ({state.path}); nothing was run, try again when it has finished"
            return dict(plan_sha=sha(json.dumps(plan, sort_keys=True, default=str))[:16], status="rejected", executed=0, reused=0, skipped=0, halted_at=None,
                        reason=why, steps=[], bypassed_model_requests=0, text="PLAN REJECTED: " + why)
        return _run_plan(plan, root=root, exec_fn=exec_fn, policy=policy, state=state, cert_path=cert_path, evidence_refs=evidence_refs, clock=clock)


def _run_plan(plan, *, root, exec_fn, policy: Policy, state: TaskState, cert_path=None, evidence_refs=False, clock=time.monotonic):
    """Execute `plan`. `exec_fn(cmd, timeout) -> (return_code, stdout, stderr)` is the SAME executor the native run tool uses.
    Returns a dict; result['text'] is what goes back to the model."""
    state.d["plans"] += 1
    psha = sha(json.dumps(plan, sort_keys=True, default=str))
    errs = validate(plan, policy, state)
    if state.corrupt:
        errs = [f"persisted guard state at {state.path} is unreadable ({state.corrupt}); refusing to run because budgets and dedupe records cannot be trusted. "
                f"Review it, then move or delete the file deliberately."] + list(errs)
    res = dict(plan_sha=psha[:16], status="rejected", executed=0, reused=0, skipped=0, halted_at=None, reason=None, steps=[],
              bypassed_model_requests=0)
    certs = []

    def finish():
        res["text"] = _render(res, state, evidence_refs)
        if cert_path:
            p = pathlib.Path(cert_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("a", encoding="utf-8") as f:
                for c in certs + [dict(v=1, kind="plan", plan_sha=psha, status=res["status"], halted_at=res["halted_at"],
                                       reason=res["reason"], executed=res["executed"], reused=res["reused"],
                                       bypassed_model_requests=res["bypassed_model_requests"])]:
                    f.write(json.dumps(c) + "\n")
        state.save()
        return res

    if errs:
        res["reason"] = "; ".join(errs)[:1500]
        return finish()
    steps = plan["steps"]
    t0 = clock()
    before = snapshot(root, policy.snapshot_limit)
    prior = state.d["failed_plans"].get(psha)
    if prior and prior == _fp(before):
        res["reason"] = "identical plan already halted and nothing changed since; change the plan or the files (no automatic retry)"
        return finish()
    if state.d["steps_total"] + len(steps) > policy.max_steps_per_task:
        res["reason"] = f"per-task plan-step budget exhausted ({state.d['steps_total']}/{policy.max_steps_per_task})"
        return finish()
    status: dict[str, str] = {}
    cur = before
    halted = False

    def step_cert(s, rc, o, e, st, extra=None):
        certs.append(dict(v=1, kind="step", plan_sha=psha, step=s["id"], cmd_sha=sha(s["cmd"]), cmd=s["cmd"], return_code=rc,
                          stdout_sha=sha(o or ""), stderr_sha=sha(e or ""), guard=s.get("guard", {"return_code": 0}), status=st,
                          effect=s.get("effect", "write"), state_before=_fp(cur), **(extra or {})))

    for level in _levels(steps):
        if halted:
            break
        runnable = []
        for s in level:
            deps_ok = all(status.get(d) in ("passed", "reused") or (s.get("when") and s["when"]["step"] == d) for d in s.get("after") or [])
            when = s.get("when")
            when_ok = True
            if when:
                st = status.get(when["step"])
                when_ok = (st in ("passed", "reused")) if when["outcome"] == "pass" else (st in ("failed", "violation"))
            if deps_ok and when_ok:
                runnable.append(s)
            else:
                status[s["id"]] = "skipped"
                res["skipped"] += 1
                res["steps"].append(dict(id=s["id"], status="skipped"))
        parallel = len(runnable) > 1 and all(s.get("effect", "write") == "pure" for s in runnable)
        groups = [runnable] if parallel else [[s] for s in runnable]
        for grp in groups:
            if halted:
                break
            for s in grp:
                for p in s.get("reads") or []:
                    try:
                        now = sha((pathlib.Path(root) / p).read_bytes())
                    except OSError:
                        now = None
                    obs = state.d["observed"].get(p)
                    if obs is not None and now != obs:
                        res.update(status="halted", halted_at=s["id"], reason=f"stale decision: {p} changed since the model last saw it")
                        halted = True
                        break
                if halted:
                    break
                eff = s.get("effect", "write")
                if eff == "write" and not s.get("idempotent") and sha(s["cmd"]) in state.d["intent"] and sha(s["cmd"]) not in state.d["write_done"]:
                    res.update(status="halted", halted_at=s["id"], reason="indeterminate: an earlier attempt of this write command started but its completion was never recorded (crash or interruption). It may or may not have taken effect: reconcile by hand, then mark the step idempotent or clear it from the task state")
                    halted = True
                    break
                if eff == "write" and not s.get("idempotent") and sha(s["cmd"]) in state.d["write_done"]:
                    res.update(status="halted", halted_at=s["id"], reason="duplicate side effect: this write command already ran in this task")
                    halted = True
                    break
                failed_at = state.d.setdefault("write_failed", {}).get(sha(s["cmd"]))
                if eff == "write" and not s.get("idempotent") and failed_at is not None and failed_at == _fp(cur):
                    res.update(status="halted", halted_at=s["id"], reason="this write command failed earlier and nothing has changed since; fix the cause first (a retry is allowed once the files change)")
                    halted = True
                    break
                if clock() - t0 > policy.max_plan_s:
                    res.update(status="halted", halted_at=s["id"], reason="plan time budget exhausted")
                    halted = True
                    break
            if halted:
                break
            todo, reused = [], []
            for s in grp:
                key = sha(s["cmd"] + "|" + _fp(cur))
                if s.get("effect", "write") == "pure" and not s.get("volatile") and key in state.d["pure_cache"]:
                    reused.append((s, state.d["pure_cache"][key]))
                else:
                    todo.append(s)
            for s, c in reused:
                status[s["id"]] = "reused"
                res["reused"] += 1
                res["steps"].append(dict(id=s["id"], status="reused", return_code=c["rc"], out=c["out"], err="", emit=bool(s.get("emit"))))
                step_cert(s, c["rc"], c["out"], "", "reused", dict(reused_from_state=_fp(cur)))
            if not todo:
                continue
            remaining = max(1, int(min(policy.max_step_s, policy.max_plan_s - (clock() - t0))))
            for s in todo:  # write-ahead intent: persisted BEFORE the side effect, so a crash cannot lose the fact that it may have happened
                if s.get("effect", "write") == "write" and sha(s["cmd"]) not in state.d["intent"]:
                    state.d["intent"].append(sha(s["cmd"]))
            if any(s.get("effect", "write") == "write" for s in todo):
                state.save()
            if parallel and len(todo) > 1:
                with cf.ThreadPoolExecutor(max_workers=min(4, len(todo))) as ex:
                    outs = list(ex.map(lambda s: exec_fn(s["cmd"], remaining), todo))
            else:
                outs = [exec_fn(s["cmd"], remaining) for s in todo]
            after = snapshot(root, policy.snapshot_limit)
            diff = _changed(cur, after)
            if diff is None and "state_unknown" not in res:
                res["state_unknown"] = f"workspace has more than {policy.snapshot_limit} files: pure-step and stale-state checks are not verified this run"
            state.d["steps_total"] += len(todo)
            for s, (rc, o, e) in zip(todo, outs):
                res["executed"] += 1
                ok = _guard(s.get("guard", {"return_code": 0}), rc, o or "", e or "")
                eff = s.get("effect", "write")
                viol = eff == "pure" and bool(diff)  # diff None (unknown) is not evidence of a change
                st = "violation" if viol else ("passed" if ok else "failed")
                status[s["id"]] = st
                res["steps"].append(dict(id=s["id"], status=st, return_code=rc, out=o or "", err=e or "", emit=bool(s.get("emit"))))
                step_cert(s, rc, o, e, st, dict(changed_files=len(diff)) if diff is not None else dict(changed_files=None, state_unknown=True))
                if eff == "write" and ok:
                    state.d["write_done"].append(sha(s["cmd"]))
                    state.d.setdefault("write_failed", {}).pop(sha(s["cmd"]), None)
                elif eff == "write":  # a failed write may still have had effects, but it is not "done": a retry is allowed once the files change
                    state.d.setdefault("write_failed", {})[sha(s["cmd"])] = _fp(after)
                if eff == "write":
                    if sha(s["cmd"]) in state.d["intent"]:
                        state.d["intent"].remove(sha(s["cmd"]))
                    for p in s.get("writes") or []:
                        state.observe(root, p)
                if eff == "pure" and ok and not viol and not s.get("volatile") and diff is not None:
                    state.d["pure_cache"][sha(s["cmd"] + "|" + _fp(cur))] = dict(rc=rc, out=(o or "")[-8000:])
                if viol:
                    state.d["tainted"].append(s["cmd"])
                    res.update(status="halted", halted_at=s["id"], reason=f"unexpected state change by a step declared pure: {diff[:5]}")
                    halted = True
                elif not ok and s.get("on_fail", "halt") == "halt" and not halted:
                    res.update(status="halted", halted_at=s["id"], reason="guard failed")
                    halted = True
            cur = after
    if res["status"] == "rejected":
        res["status"] = "completed"
    res["bypassed_model_requests"] = max(0, res["executed"] + res["reused"] - 1)
    if res["status"] == "halted":
        state.d["failed_plans"][psha] = _fp(cur)
    return finish()


def _render(res, state, evidence_refs):
    lines = [f"plan {res['plan_sha']}: {res['status']}" + (f" at step {res['halted_at']}: {res['reason']}" if res["status"] == "halted"
             else (f": {res['reason']}" if res["reason"] else "")) + f" ({res['executed']} run, {res['reused']} reused, {res['skipped']} skipped)"]
    n = len(res["steps"])
    for i, s in enumerate(res["steps"]):
        line = f"- {s['id']}: {s['status']}" + (f" exit {s['return_code']}" if "return_code" in s else "")
        show = s["status"] in ("failed", "violation") or s.get("emit") or i == n - 1
        out = ((s.get("out") or "") + (("\n" + s["err"]) if s.get("err") else "")).strip()
        if show and out:
            line += "\n" + present(out[-2500:], state, evidence_refs)
        elif out:
            line += f" ({len(out)} chars of output hidden; guard passed)" if s["status"] in ("passed", "reused") else ""
        lines.append(line)
    return "\n".join(lines)


def present(text, state: TaskState, enabled: bool) -> str:
    """Content-addressed evidence references: identical large outputs already delivered in this task are sent as a reference."""
    if not enabled or len(text) < 300:
        return text
    h = sha(text)[:12]
    seen = state.d["evidence_seen"]
    if h in seen:
        seen[h] += 1
        return f"[evidence {h}: identical to output already shown earlier in this task, {len(text)} chars]"
    seen[h] = 1
    return text


def optimize_plan(plan, run_scenarios):
    """Deterministic candidate transformations of a plan, accepted only if `run_scenarios(plan)` returns identical observable
    outcomes AND fewer step executions. `run_scenarios` is supplied by the caller (synthetic scenarios, no model).
    Transformations: drop later duplicates of an identical pure step; transitive reduction of `after`.
    Returns (best_plan, report)."""
    base_out, base_cost = run_scenarios(plan)
    best, best_cost, tried = plan, base_cost, []
    for name, fn in (("dedupe_pure", _dedupe_pure), ("transitive_reduction", _reduce_deps)):
        cand = fn(best)
        if cand == best:
            continue
        out, cost = run_scenarios(cand)
        accepted = out == base_out and cost <= best_cost
        tried.append(dict(transform=name, accepted=accepted, cost_before=best_cost, cost_after=cost, outcomes_equal=out == base_out))
        if accepted:
            best, best_cost = cand, cost
    return best, dict(baseline_cost=base_cost, final_cost=best_cost, tried=tried)


def _dedupe_pure(plan):
    seen, rename, out = {}, {}, []
    for s in plan["steps"]:
        k = (s["cmd"], s.get("effect", "write"), json.dumps(s.get("guard"), sort_keys=True))
        if s.get("effect") == "pure" and k in seen and not s.get("when") and not s.get("emit"):
            rename[s["id"]] = seen[k]
            continue
        if s.get("effect") == "pure":
            seen.setdefault(k, s["id"])
        out.append(s)
    fixed = []
    for s in out:
        s = dict(s)
        if s.get("after"):
            s["after"] = sorted({rename.get(d, d) for d in s["after"]})
        fixed.append(s)
    return dict(plan, steps=fixed)


def _reduce_deps(plan):
    by = {s["id"]: s for s in plan["steps"]}

    def anc(i, acc):
        for d in by[i].get("after") or []:
            if d not in acc:
                acc.add(d)
                anc(d, acc)
        return acc

    out = []
    for s in plan["steps"]:
        s = dict(s)
        deps = list(s.get("after") or [])
        if deps:
            s["after"] = [d for d in deps if not any(d in anc(o, set()) for o in deps if o != d)]
        out.append(s)
    return dict(plan, steps=out)
