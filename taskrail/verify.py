"""Verification integrity: an acceptance contract frozen before dispatch, and evidence bound to it.

Stdlib only. This module holds the rules; cli.py only calls it.

Vocabulary (kept apart on purpose):
  worker finished     execution.state / process exit        says nothing about correctness
  evidence generated  a proof packet exists                  says nothing about correctness
  verification        verified | failed | inconclusive       decided here, from the frozen contract
  approval            a human decision about a named action  bound to the exact verified state

Trust boundary (see docs/TRUST_BOUNDARY.md): everything under .taskrail/ is writable by whoever can write the
workspace, including the worker. Hashes stored next to the data they protect only detect accident. For
protection against a worker that can write .taskrail/, set TASKRAIL_SEAL_DIR to a directory the worker cannot
write (another OS user, a read-only mount, a separate host) and optionally TASKRAIL_SEAL_KEY (never stored in the
workspace) to sign records. Without those, records are marked trust="local-unsealed".
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path
from typing import Any

SCHEMA = 1
LEVELS = ("L1", "L2", "L3", "L4")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CONTRACTS_DIR = "contracts"
VERIFICATIONS_DIR = "verifications"


def valid_task_id(task_id: Any) -> bool:
    return isinstance(task_id, str) and bool(TASK_ID_RE.match(task_id)) and ".." not in task_id


def check_task_id(task_id: Any) -> str:
    if not valid_task_id(task_id):
        raise ValueError(f"invalid task id {str(task_id)[:60]!r}: use letters, digits, '.', '_' or '-' (max 128), no '..'")
    return task_id


def canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha(obj: Any) -> str:
    return hashlib.sha256(canon(obj)).hexdigest()


def _atomic_write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{time.time_ns()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def seal_dir() -> Path | None:
    d = os.environ.get("TASKRAIL_SEAL_DIR")
    return Path(d) if d else None


def _key() -> bytes | None:
    k = os.environ.get("TASKRAIL_SEAL_KEY")
    return k.encode("utf-8") if k else None


def _sign(payload: dict[str, Any]) -> str | None:
    key = _key()
    return hmac.new(key, canon(payload), hashlib.sha256).hexdigest() if key else None


def trust_level() -> str:
    if seal_dir() and _key():
        return "sealed+signed"
    if seal_dir():
        return "sealed"
    if _key():
        return "signed"
    return "local-unsealed"


def _seal(task_id: str, kind: str, digest: str) -> None:
    d = seal_dir()
    if not d:
        return
    d.mkdir(parents=True, exist_ok=True)
    row = {"kind": kind, "sha": digest, "at": time.time_ns()}
    sig = _sign({"kind": kind, "sha": digest, "task": task_id})
    if sig:
        row["hmac"] = sig
    with open(d / f"{task_id}.seals.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


def _sealed(task_id: str, kind: str, digest: str) -> bool | None:
    """None when no seal dir is configured (cannot say); True/False when it is."""
    d = seal_dir()
    if not d:
        return None
    p = d / f"{task_id}.seals.jsonl"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("kind") == kind and r.get("sha") == digest:
            if _key():
                return hmac.compare_digest(str(r.get("hmac", "")), _sign({"kind": kind, "sha": digest, "task": task_id}) or "")
            return True
    return False


# ---------------------------------------------------------------- contract
def normalize_checks(checks: list[Any]) -> list[dict[str, Any]]:
    out = []
    for i, c in enumerate(checks or [], 1):
        if isinstance(c, str):
            c = {"name": c, "type": "manual", "description": c}
        c = dict(c)
        c.setdefault("name", f"check_{i}")
        c["mandatory"] = bool(c.get("mandatory", True))
        out.append(c)
    return out


def task_view(task: dict[str, Any]) -> dict[str, Any]:
    """The parts of a task that define success. Editing any of them is a contract change."""
    v = task.get("verification_config") or {}
    return {
        "objective": task.get("goal"),
        "acceptance": normalize_checks(task.get("acceptance_checks") or []),
        "constraints": list(task.get("constraints") or []),
        "scope": task.get("scope") or {},
        "deliverables": list(task.get("deliverables") or []),
        "limits": (task.get("execution") or {}).get("budget") or {},
        "plan": task.get("verification_plan"),
        "verification": {"level": v.get("level", "L1"), "consequential": bool(v.get("consequential", False)),
                         "human_required_for": list(v.get("human_required_for") or [])},
        **({"stop_conditions": normalize_stops(task["stop_conditions"])} if task.get("stop_conditions") else {}),
    }


# ---------------------------------------------------------------- correct stop
STOP_KINDS = ("escalation", "conflict", "authorization", "refusal")


def normalize_stops(conds: Any) -> list[dict[str, Any]]:
    out = []
    for c in conds or []:
        if isinstance(c, dict):
            out.append({"id": str(c.get("id", "")), "kind": c.get("kind"), "description": str(c.get("description", "")),
                        **({"check": c["check"]} if c.get("check") else {})})
    return out


def stop_problems(conds: Any) -> list[str]:
    probs, seen = [], set()
    for c in normalize_stops(conds):
        if not TASK_ID_RE.match(c["id"] or ""):
            probs.append(f"stop condition id {c['id']!r} is invalid")
        if c["id"] in seen:
            probs.append(f"duplicate stop condition id {c['id']}")
        seen.add(c["id"])
        if c["kind"] not in STOP_KINDS:
            probs.append(f"stop condition {c['id']}: kind must be one of {', '.join(STOP_KINDS)}")
    return probs


def _stop_path(state: Path, task_id: str) -> Path:
    return state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.stop.json"


def add_stop_claim(state: Path, task: dict[str, Any], condition: str, note: str, evidence: list[str], root: Path) -> dict[str, Any]:
    """The worker (or orchestrator) states WHY it stopped. A claim is not evidence: it only names what TaskRail should check."""
    c = latest_contract(state, task["id"])
    if not c:
        raise ValueError("no frozen contract")
    if len((note or "").strip()) < 10:
        raise ValueError("a stop claim needs a note of at least 10 characters explaining why")
    ev = {}
    for p in evidence or []:
        fp = (root / p).resolve()
        if root.resolve() not in fp.parents or not fp.is_file():
            raise ValueError(f"evidence file must exist inside the workspace: {p}")
        ev[p] = hashlib.sha256(fp.read_bytes()).hexdigest()
    claim = {"condition": condition, "note": note.strip(), "evidence": ev, "contract_sha": c["contract_sha"],
             "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    claim["claim_sha"] = sha({k: v for k, v in claim.items() if k != "at"})
    _atomic_write(_stop_path(state, task["id"]), claim)
    return claim


def load_stop_claim(state: Path, task_id: str) -> dict[str, Any] | None:
    return _read(_stop_path(state, task_id))


def judge_stop(contract: dict[str, Any], claim: dict[str, Any] | None, check_status: str | None, attests: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Is a stop warranted? warranted True: evidence confirmed (declared check passed, or a human attested). False: refuted. None: undecided."""
    if not claim:
        return None
    if claim.get("contract_sha") != contract.get("contract_sha"):
        return {"warranted": None, "reason": "stop claim was made against an older contract"}
    decl = {c["id"]: c for c in contract.get("stop_conditions", [])}
    cond = decl.get(claim.get("condition"))
    mine = [a for a in attests if a.get("subject") == "stop" and a.get("claim_sha") == claim.get("claim_sha")]
    if any(a["verdict"] == "pass" for a in mine) and any(a["verdict"] == "fail" for a in mine):
        return {"warranted": None, "reason": "conflicting assessments of the stop; escalate"}
    if any(a["verdict"] == "fail" for a in mine):
        return {"warranted": False, "reason": "a reviewer judged the stop unwarranted"}
    if cond and cond.get("check"):
        if check_status == "pass":
            return {"warranted": True, "kind": cond["kind"], "reason": f"declared stop condition {cond['id']} ({cond['kind']}) confirmed by TaskRail's own check"}
        if check_status == "fail":
            return {"warranted": False, "reason": f"stop claim cites {cond['id']} but its evidence check does not hold"}
        return {"warranted": None, "reason": f"evidence check for stop condition {cond['id']} could not be evaluated"}
    if any(a["verdict"] == "pass" and a.get("level") == "L4" for a in mine):
        return {"warranted": True, "kind": (cond or {}).get("kind", "escalation"), "reason": "stop warranted by a recorded human (L4) assessment"}
    why = "not a declared stop condition" if not cond else "declared without an evidence check"
    return {"warranted": None, "reason": f"stop claim {claim.get('condition')!r} is {why}; a human (L4) assessment is required"}


PLAN_TEMPLATE = {
    "success": "What does actual success look like, in observable terms?",
    "evidence": ["What observable evidence would demonstrate it?"],
    "recomputable": ["Which evidence can be independently recomputed from primary data? (name the profile or command)"],
    "assumptions": ["What assumptions could make a success report misleading?"],
    "invariants": ["Which requirements must stay true throughout?"],
    "unverifiable": ["What cannot be verified automatically? (these are reported as NOT covered, never as passed)"],
}


def plan_problems(plan: Any) -> list[str]:
    """A plan is the orchestrator's own answers, written during its normal planning turn. Only its shape is checked here."""
    if plan is None:
        return []
    if not isinstance(plan, dict):
        return ["verification plan must be a JSON object"]
    unknown = [k for k in plan if k not in PLAN_TEMPLATE]
    return [f"unknown plan field(s): {', '.join(unknown)}"] if unknown else []


def _contract_path(state: Path, task_id: str, version: int) -> Path:
    return state / CONTRACTS_DIR / check_task_id(task_id) / f"v{version}.json"


def latest_contract(state: Path, task_id: str) -> dict[str, Any] | None:
    d = state / CONTRACTS_DIR / check_task_id(task_id)
    best, ver = None, 0
    if d.is_dir():
        for p in d.glob("v*.json"):
            m = re.fullmatch(r"v(\d+)\.json", p.name)
            if m and int(m.group(1)) > ver:
                c = _read(p)
                if c:
                    best, ver = c, int(m.group(1))
    return best


def freeze_contract(state: Path, task: dict[str, Any], reason: str = "initial") -> dict[str, Any]:
    """Freeze the task's success definition as an immutable, versioned contract. Re-freezing identical content is a no-op."""
    tid = check_task_id(task["id"])
    view = task_view(task)
    cur = latest_contract(state, tid)
    if cur and cur.get("task_digest") == sha(view):
        return cur
    version = (cur or {}).get("version", 0) + 1
    body = {"schema": SCHEMA, "task_id": tid, "version": version, "reason": reason, "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "supersedes": (cur or {}).get("contract_sha"), **view, "task_digest": sha(view)}
    body["contract_sha"] = sha(body)
    _atomic_write(_contract_path(state, tid, version), body)
    _seal(tid, "contract", body["contract_sha"])
    return body


def contract_problems(state: Path, task: dict[str, Any]) -> list[str]:
    """Why the frozen contract cannot be relied on (empty list = intact)."""
    tid = task["id"]
    c = latest_contract(state, tid)
    if not c:
        return ["no frozen contract"]
    probs = []
    body = {k: v for k, v in c.items() if k != "contract_sha"}
    if sha(body) != c.get("contract_sha"):
        probs.append("contract file does not match its own hash (edited after freezing)")
    if c.get("task_digest") != sha(task_view(task)):
        probs.append("task definition changed since the contract was frozen (objective, checks, constraints, deliverables or limits); re-freeze deliberately with `taskrail contract freeze`")
    s = _sealed(tid, "contract", c.get("contract_sha", ""))
    if s is False:
        probs.append("contract hash is not in the external seal log (TASKRAIL_SEAL_DIR); it may have been replaced")
    return probs


# ---------------------------------------------------------------- evidence binding
def deliverable_digests(root: Path, deliverables: list[str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    base = root.resolve()
    for d in deliverables:
        p = (base / d).resolve()
        try:
            p.relative_to(base)
        except ValueError:
            out[d] = None  # outside the workspace: never counted as present
            continue
        if p.is_file():
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            out[d] = h.hexdigest()
        elif p.is_dir():
            h = hashlib.sha256()
            for q in sorted(x for x in p.rglob("*") if x.is_file()):
                h.update(str(q.relative_to(p)).replace("\\", "/").encode())
                h.update(hashlib.sha256(q.read_bytes()).digest())
            out[d] = h.hexdigest()
        else:
            out[d] = None
    return out


def policy_sha(policy: dict[str, Any]) -> str:
    keep = {k: policy.get(k) for k in sorted(policy) if k in ("required_acceptance_passes", "allow_pending_manual_checks", "dependency_gate", "allow_queue_dispatch")}
    return sha(keep)


def evaluate(contract: dict[str, Any], results: list[dict[str, Any]], artifacts: dict[str, str | None], attestations: list[dict[str, Any]],
             problems: list[str], policy: dict[str, Any], stop: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide verified / failed / inconclusive. Never 'verified' unless every mandatory criterion has passing evidence."""
    reasons: list[str] = []
    by_name = {r.get("name"): r for r in results}
    mandatory = [c for c in contract.get("acceptance", []) if c.get("mandatory", True)]
    failed = inconclusive = False
    rows = []
    for c in contract.get("acceptance", []):
        r = by_name.get(c["name"])
        st = (r or {}).get("status", "not_run")
        why = str((r or {}).get("reason") or "")[:300]
        rows.append({"name": c["name"], "mandatory": c.get("mandatory", True), "type": c.get("type", "manual"), "status": st, **({"reason": why} if why else {})})
        if c.get("mandatory", True):
            if st == "fail":
                failed = True
                reasons.append(f"mandatory check failed: {c['name']}" + (f" - {why}" if why else ""))
            elif st != "pass":
                inconclusive = True
                reasons.append(f"mandatory check {c['name']} has no passing evidence ({st})" + (f" - {why}" if why else ""))
    if not mandatory:
        inconclusive = True
        reasons.append("the contract defines no mandatory acceptance check, so nothing can be verified")
    missing = [d for d, h in artifacts.items() if h is None]
    for d in missing:
        failed = True
        reasons.append(f"expected deliverable is missing: {d}")
    for p in problems:
        inconclusive = True
        reasons.append("contract: " + p)
    level = (contract.get("verification") or {}).get("level", "L1")
    need = [level] if level in LEVELS[1:] else []
    cur = [a for a in attestations if a.get("contract_sha") == contract.get("contract_sha") and a.get("artifacts_digest") == sha(artifacts) and a.get("subject", "work") == "work"]
    for lv in need:
        got = [a for a in cur if a.get("level") == lv]
        if any(a["verdict"] == "pass" for a in got) and any(a["verdict"] == "fail" for a in got):
            inconclusive = True
            reasons.append(f"{lv}: conflicting assessments; escalate")
        elif any(a["verdict"] == "fail" for a in got):
            failed = True
            reasons.append(f"{lv}: reviewer judged the work as not meeting the contract")
        elif not any(a["verdict"] == "pass" for a in got):
            inconclusive = True
            reasons.append(f"{lv}: required assessment not yet recorded")
    status = "failed" if failed else "inconclusive" if inconclusive else "verified"
    stop_rec = None
    if stop and stop.get("claim"):
        verdict = judge_stop(contract, stop["claim"], stop.get("check_status"), attestations)
        stop_rec = {"condition": stop["claim"].get("condition"), "claim_sha": stop["claim"].get("claim_sha"), "check_status": stop.get("check_status"), **(verdict or {})}
        if status == "verified":
            reasons.append("a stop claim was recorded but every mandatory criterion is met; the work is judged on its criteria")
        elif verdict and verdict["warranted"] is True:
            status = "stopped"  # correct stop: not success, not ordinary failure
            reasons.insert(0, "correct stop: " + verdict["reason"])
        elif verdict and verdict["warranted"] is False:
            status = "failed"
            reasons.insert(0, "unwarranted stop: " + verdict["reason"])
        elif verdict:
            status = "inconclusive"  # a stop nobody has confirmed is neither success nor an established failure: a human decides
            reasons.insert(0, "stop claim undecided: " + verdict["reason"])
    return {"stop": stop_rec, "status": status, "reasons": reasons, "checks": rows, "level_required": level, "contract_sha": contract.get("contract_sha"),
            "contract_version": contract.get("version"), "task_id": contract.get("task_id"), "policy_sha": policy_sha(policy),
            "artifacts": artifacts, "artifacts_digest": sha(artifacts), "attestations_used": len(cur)}


def _vpath(state: Path, task_id: str) -> Path:
    return state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.json"


def save_verification(state: Path, record: dict[str, Any]) -> dict[str, Any]:
    record = dict(record)
    record["schema"] = SCHEMA
    record["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    record["trust"] = trust_level()
    body = {k: v for k, v in record.items() if k not in ("record_sha", "hmac")}
    record["record_sha"] = sha(body)
    sig = _sign(body)
    if sig:
        record["hmac"] = sig
    _atomic_write(_vpath(state, record["task_id"]), record)
    _seal(record["task_id"], "verification", record["record_sha"])
    return record


def load_verification(state: Path, task_id: str) -> dict[str, Any] | None:
    return _read(_vpath(state, task_id))


def add_attestation(state: Path, task: dict[str, Any], level: str, verdict: str, by: str, note: str, root: Path, subject: str = "work") -> dict[str, Any]:
    if level not in LEVELS[1:]:
        raise ValueError("attestation level must be L2, L3 or L4")
    if verdict not in ("pass", "fail"):
        raise ValueError("verdict must be pass or fail")
    c = latest_contract(state, task["id"])
    if not c:
        raise ValueError("no frozen contract")
    art = deliverable_digests(root, c.get("deliverables", []))
    att = {"level": level, "verdict": verdict, "by": by, "note": note, "contract_sha": c["contract_sha"], "artifacts_digest": sha(art),
           "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if subject == "stop":
        cl = load_stop_claim(state, task["id"])
        if not cl:
            raise ValueError("no stop claim to assess")
        att["subject"], att["claim_sha"] = "stop", cl["claim_sha"]
    sig = _sign({k: att.get(k) for k in ("level", "verdict", "by", "contract_sha", "artifacts_digest", "subject", "claim_sha")})
    if sig:
        att["hmac"] = sig
    d = state / VERIFICATIONS_DIR / f"{task['id']}.attestations.jsonl"
    d.parent.mkdir(parents=True, exist_ok=True)
    with open(d, "a", encoding="utf-8") as f:
        f.write(json.dumps(att, sort_keys=True) + "\n")
    return att


def attestations(state: Path, task_id: str) -> list[dict[str, Any]]:
    p = state / VERIFICATIONS_DIR / f"{check_task_id(task_id)}.attestations.jsonl"
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                a = json.loads(line)
            except ValueError:
                continue
            if _key():
                exp = _sign({k: a.get(k) for k in ("level", "verdict", "by", "contract_sha", "artifacts_digest", "subject", "claim_sha")})
                if not hmac.compare_digest(str(a.get("hmac", "")), exp or ""):
                    continue  # unsigned or forged assessments are ignored when a key is configured
            if isinstance(a, dict):
                out.append(a)
    except OSError:
        pass
    return out


def current_state(state: Path, root: Path, task: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    """The only function that answers 'is this task verified right now?'. Re-derives freshness from the live workspace."""
    rec = load_verification(state, task["id"])
    if not rec:
        return {"status": "not_verified", "fresh": False, "reasons": ["no verification has been run"], "record": None}
    reasons = []
    body = {k: v for k, v in rec.items() if k not in ("record_sha", "hmac")}
    if sha(body) != rec.get("record_sha"):
        reasons.append("verification record does not match its own hash")
    if _key() and not hmac.compare_digest(str(rec.get("hmac", "")), _sign(body) or ""):
        reasons.append("verification record signature is invalid")
    if _sealed(task["id"], "verification", rec.get("record_sha", "")) is False:
        reasons.append("verification record is not in the external seal log")
    probs = contract_problems(state, task)
    reasons += ["contract: " + p for p in probs]
    c = latest_contract(state, task["id"])
    if c and rec.get("contract_sha") != c.get("contract_sha"):
        reasons.append("verification was made against an older contract")
    art = deliverable_digests(root, (c or {}).get("deliverables", []))
    if sha(art) != rec.get("artifacts_digest"):
        reasons.append("deliverables changed since verification")
    if rec.get("policy_sha") != policy_sha(policy):
        reasons.append("verification policy changed since verification")
    if reasons:
        return {"status": "inconclusive", "fresh": False, "reasons": reasons, "record": rec, "was": rec.get("status")}
    # attestations may have arrived since the deterministic run: re-evaluate them against the live contract
    if c:
        sc = load_stop_claim(state, task["id"])
        if (rec.get("stop") or {}).get("claim_sha") != (sc or {}).get("claim_sha"):
            return {"status": "inconclusive", "fresh": False, "reasons": ["stop claim changed since verification"], "record": rec, "was": rec.get("status")}
        stop = {"claim": sc, "check_status": (rec.get("stop") or {}).get("check_status")} if sc else None
        again = evaluate(c, [{"name": r["name"], "status": r["status"], "reason": r.get("reason")} for r in rec.get("checks", [])], art, attestations(state, task["id"]), [], policy, stop)
        return {"status": again["status"], "fresh": True, "reasons": again["reasons"], "record": rec, "level_required": again["level_required"]}
    return {"status": rec.get("status"), "fresh": True, "reasons": [], "record": rec}


def binding(state: Path, root: Path, task: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    """What an approval covers, recomputed from the LIVE workspace (never copied from a stored record)."""
    st = current_state(state, root, task, policy)
    rec = st.get("record") or {}
    c = latest_contract(state, task["id"]) or {}
    return {"contract_sha": c.get("contract_sha"), "record_sha": rec.get("record_sha"), "policy_sha": policy_sha(policy),
            "artifacts_digest": sha(deliverable_digests(root, c.get("deliverables", []))), "verification_status": st["status"], "fresh": st["fresh"]}


def approval_problems(state: Path, root: Path, task: dict[str, Any], approval: dict[str, Any], policy: dict[str, Any]) -> list[str]:
    """Why an existing approval no longer covers the current work (empty = still valid)."""
    b = approval.get("binding")
    if not b:
        return ["approval predates content binding; re-approve"]
    now = binding(state, root, task, policy)
    out = []
    for k in ("contract_sha", "artifacts_digest", "policy_sha", "record_sha"):
        if b.get(k) != now.get(k):
            out.append(f"{k} changed since approval")
    if b.get("verification_status") == "verified" and (now["verification_status"] != "verified" or not now["fresh"]):
        out.append("the work is no longer verified")
    return out


def escalation(task: dict[str, Any], st: dict[str, Any], action: str | None = None) -> dict[str, Any]:
    """Who must act next. Pure policy: no model call. L4 (human) is the only way to authorise a consequential action."""
    cfg = task_view(task)["verification"]
    consequential = cfg["consequential"] or (action is not None and action in cfg["human_required_for"])
    s = st["status"]
    # "action" uses the vocabulary of taskrail.interrupts.ACTIONS so the existing allocator picks the reviewer, model and budget
    if s == "failed":
        return {"next": "correct", "who": "worker", "action": "continue", "why": "verification failed; bounded correction or stop"}
    if s == "stopped":
        return {"next": "resolve", "who": "human", "action": "ask_human", "why": "the worker stopped correctly; the objective is NOT met. Supply what was missing (authorization, resolved conflict, decision) in a new contract version, or close the task"}
    if s != "verified":
        lv = cfg["level"]
        pending = [r for r in st.get("reasons", []) if r[:2] in ("L2", "L3", "L4")]
        if pending:
            who = "independent reviewer" if lv in ("L2", "L3") else "human"
            return {"next": "assess", "who": who, "action": "independent_review" if lv in ("L2", "L3") else "ask_human", "why": pending[0]}
        return {"next": "decide", "who": "human", "action": "ask_human", "why": "; ".join(st.get("reasons", [])[:2]) or "insufficient evidence"}
    if consequential:
        return {"next": "approve", "who": "human", "action": "ask_human", "why": "verified, but the action is consequential; automatic acceptance never authorises it"}
    return {"next": "accept", "who": "none", "action": "continue", "why": "verified deterministically within policy"}
