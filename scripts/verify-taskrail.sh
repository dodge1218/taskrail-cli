#!/usr/bin/env bash
# End-to-end check of an INSTALLED TaskRail through its real programs. No model, no network, nothing outside a temporary folder.
#
#   pip install .                                  # in this checkout, in a virtual environment
#   bash scripts/verify-taskrail.sh                # the taskrail on PATH
#   bash scripts/verify-taskrail.sh .venv/bin      # the programs in this folder (Windows, Git Bash: .venv/Scripts)
#   bash scripts/verify-taskrail.sh --with-tests   # then also the unit suite of this checkout (minutes)
#
# Exit 0: every step passed. Exit 1: "FAILED at step <name>" and what was wrong. Exit 2: no usable installation.
# TaskRail binds a verification to the files in the workspace and to its policy. So whatever a step needs is written BEFORE
# `taskrail proof`, and a policy change means a new proof and approval; steps that break this on purpose expect a refusal.
[ -n "${BASH_VERSION:-}" ] || exec bash "$0" "$@"
set -Eeuo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bin="" with_tests=0
for arg in "$@"; do
  case "$arg" in
    --with-tests) with_tests=1 ;;
    -h|--help) sed -n '2,12s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
    -*) echo "unknown option: $arg" >&2; exit 2 ;;
    *) bin="$arg" ;;
  esac
done

no_install() { echo "NO USABLE INSTALLATION: $1. Install this checkout first (pip install .) or name the folder that holds the taskrail program." >&2; exit 2; }
if [[ -z "$bin" ]]; then
  found="$(command -v taskrail || true)"
  [[ -n "$found" ]] || no_install "there is no taskrail program on PATH"
  bin="$(dirname "$found")"
fi
[[ -d "$bin" ]] || no_install "the folder $bin does not exist"
bin="$(cd "$bin" && pwd)"
[[ -x "$bin/taskrail" || -x "$bin/taskrail.exe" ]] || no_install "there is no taskrail program in $bin"
py=""
for candidate in "$bin/python" "$bin/python.exe" "$(command -v python3 || true)" "$(command -v python || true)"; do
  if [[ -n "$candidate" ]] && "$candidate" -c "import sys; sys.exit(sys.version_info < (3, 10))" >/dev/null 2>&1; then py="$candidate"; break; fi
done
[[ -n "$py" ]] || no_install "no Python 3.10 or newer was found"

tmp="$(mktemp -d "${TMPDIR:-/tmp}/taskrail-verify-XXXXXX")"
step="start"
finish() {
  local code=$?
  trap - EXIT ERR
  cd /
  rm -rf "$tmp" 2>/dev/null || { sleep 2; rm -rf "$tmp"; } || echo "could not remove $tmp" >&2
  [[ $code -eq 0 ]] || echo "FAILED at step: $step" >&2
  exit "$code"
}
trap finish EXIT
trap 'echo "line $LINENO: exit $?: $BASH_COMMAND" >&2; exit 1' ERR
trap 'exit 130' INT TERM

server="$bin/taskrail-mcp"
# Git Bash: hand Windows programs C:/... paths, and stop it from rewriting arguments that only look like paths.
if command -v cygpath >/dev/null 2>&1; then
  tmp="$(cygpath -m "$tmp")"; repo="$(cygpath -m "$repo")"; py="$(cygpath -m "$py")"; server="$(cygpath -m "$bin")/taskrail-mcp.exe"
  export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*'
fi
# A private, empty TaskRail: no setting, key or permission of the caller, and never this checkout's source.
for name in $(compgen -e | grep '^TASKRAIL_' || true) PYTHONPATH; do unset "$name"; done
export TASKRAIL_HOME="$tmp/home" TASKRAIL_AUTH_DIR="$tmp/auth" PYTHONIOENCODING=utf-8 GIT_CEILING_DIRECTORIES="$tmp"
mkdir -p "$tmp/home" "$tmp/tools" "$tmp/material"
out="$tmp/out.txt" err="$tmp/err.txt"
echo "a small file for the context pack" > "$tmp/material/notes.txt"

# --- helpers -------------------------------------------------------------------------------------------------------------
cat > "$tmp/tools/helper.py" <<'PY'
"""helper.py expect|print|mcp OUT ERR REPO [name=value ...] EXPRESSION ...   (expressions see the last command's output)"""
import hashlib, json, re, subprocess, sys, tarfile
from pathlib import Path
mode, out, err, repo = sys.argv[1:5]
text = lambda p: Path(p).read_text(encoding="utf-8", errors="replace")
stdout = text(out) if mode != "mcp" else ""
s = stdout + (text(err) if mode != "mcp" else "")
load = lambda p: json.loads(text(p))
lines = lambda p: [json.loads(x) for x in text(p).splitlines()]
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
schema = lambda name: set(json.loads(text(f"{repo}/docs/schemas/{name}.schema.json"))["required"])
inside = lambda p: ".taskrail" + str(p).replace("\\", "/").split("/.taskrail", 1)[1]
def tar(p):
    with tarfile.open(p, "r:gz") as t:
        return {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isfile()}
names = {k: v for k, v in globals().items() if not k.startswith("_")}
rest = sys.argv[5:]
server = rest.pop(0) if mode == "mcp" else None
while rest and re.match(r"[a-z_0-9]+=(?!=)", rest[0]):
    k, v = rest.pop(0).split("=", 1)
    names[k] = v
def ev(e):
    if re.search(r"\bd\b", e):  # the output as JSON
        names["d"] = json.loads(stdout)
    if re.search(r"\b(rpc|replies)\b", e):  # MCP answers; replies = [(is error, text), ...] of the tool calls
        names["rpc"] = [json.loads(x)["result"] for x in stdout.splitlines()]
        names["replies"] = [(r["isError"], r["content"][0]["text"]) for r in names["rpc"] if "content" in r]
    return eval(e, names)
if mode == "print":
    sys.stdout.buffer.write(str(ev(rest[0])).encode("utf-8"))
elif mode == "mcp":
    msgs = [("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "verify", "version": "1"}}), ("tools/list", {})]
    msgs += [("tools/call", {"name": "taskrail_" + n, "arguments": ev(a)}) for n, a in zip(rest[::2], rest[1::2])]
    lines_in = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p}) + "\n" for i, (m, p) in enumerate(msgs))
    with open(out, "wb") as o, open(err, "wb") as e:
        sys.exit(subprocess.run([server], input=lines_in.encode("utf-8"), stdout=o, stderr=e, timeout=120).returncode)
else:
    for e in rest:
        try:
            good, why = bool(ev(e)), "is false"
        except Exception as exc:
            good, why = False, f"{type(exc).__name__}: {exc}"
        if not good:
            sys.exit(f"expected: {e}\n  {why}")
PY
cat > "$tmp/tools/write.py" <<'PY'
import sys
open(sys.argv[1], "a").write(sys.argv[2])
print("wrote", sys.argv[1])
PY
cat > "$tmp/tools/exists.py" <<'PY'
import os, sys
sys.exit(0 if os.path.isfile(sys.argv[1]) and os.path.getsize(sys.argv[1]) else 1)
PY
cat > "$tmp/tools/fail.py" <<'PY'
import sys
print("fail", file=sys.stderr); sys.exit(9)
PY
writer="\"$py\" \"$tmp/tools/write.py\""     # a worker: writes argument 2 to file argument 1
exists="\"$py\" \"$tmp/tools/exists.py\""    # a check: file argument 1 exists and is not empty
failing="\"$py\" \"$tmp/tools/fail.py\""     # a worker or check that fails

begin() { step="$1"; echo "- $step"; }
fail() { echo "line ${BASH_LINENO[${#BASH_LINENO[@]}-2]}: $1" >&2; if [[ -s "$out" || -s "$err" ]]; then echo "--- output" >&2; head -c 3000 "$out" >&2; head -c 3000 "$err" >&2; echo >&2; fi; exit 1; }
T() { "$bin/taskrail" "$@" >"$out" 2>"$err" </dev/null; }
ok() { T "$@" || fail "exit $?, expected success: taskrail $*"; }
# The command must fail AND say why; a crash is not a refusal.
refused() {
  local why="$1"; shift
  if T "$@"; then fail "succeeded, but should be refused: taskrail $*"; fi
  if grep -q "Traceback" "$out" "$err"; then fail "crashed: taskrail $*"; fi
  grep -qF -- "$why" "$out" "$err" || fail "refused, but without saying \"$why\": taskrail $*"
}
expect() { "$py" "$tmp/tools/helper.py" expect "$out" "$err" "$repo" "$@" || fail "not as expected (see above)"; }
value() { "$py" "$tmp/tools/helper.py" print "$out" "$err" "$repo" "$@"; }
active() { tr -d '\r\n' < .taskrail/active-task; }
project() { mkdir -p "$tmp/$1"; cd "$tmp/$1"; ok init --name "$1"; }
new() { ok new "$@"; task="$(active)"; }
context() { ok context --repo "$tmp/material"; [[ -s ".taskrail/task-artifacts/$task/context.json" ]] || fail "no context pack was written"; }
absent() { [[ ! -e "$1" ]] || fail "$2"; }
present() { [[ -s "$1" ]] || fail "$2"; }
mcp() {  # mcp [name=value ...] TOOL ARGUMENTS [TOOL ARGUMENTS ...]
  "$py" "$tmp/tools/helper.py" mcp "$out" "$err" "$repo" "$server" "$@" || fail "taskrail-mcp ended with $?"
}

# --- installation --------------------------------------------------------------------------------------------------------
begin "installed programs"
for name in taskrail taskrail-router taskrail-onboard taskrail-audit taskrail-usage-wrap taskrail-resources taskrail-codex taskrail-bench; do
  "$bin/$name" --help >"$out" 2>"$err" </dev/null || fail "$name --help does not work"
  expect '"usage" in s.lower()'
done
cd "$tmp"
mcp
expect 'len(rpc)==2' 'rpc[0]["serverInfo"]["version"]==re.search(r"""^version = "(.+)"$""", text(repo+"/pyproject.toml"), re.M)[1]'
for f in "$repo"/docs/schemas/*.json; do expect f="$f" 'load(f)'; done

begin "documentation of this checkout"
doc() { local f="$1"; shift; for x in "$@"; do grep -qF -- "$x" "$repo/docs/$f" || fail "docs/$f does not mention: $x"; done; }
doc QUEUE-DISPATCH-PREFLIGHT.md 'does not write a queue dispatch receipt' 'does not run workers, proof, notifications' docs/schemas/queue-dispatch-preflight.schema.json
doc QUEUE-DISPATCH-RECEIPTS.md docs/schemas/queue-dispatch.schema.json '.taskrail/queue-dispatches/<dispatch-id>/receipt.json' stdout_path proof_ran will_execute_external_adapter
doc QUEUE-DISPATCH-EXPORTS.md 'queue dispatches export <dispatch-id-or-path>' 'exports prune --dry-run --keep 10' 'exports delete <export-path-or-filename> --confirm-delete' \
  'exports deletions show <deletion-id-or-path>' 'never deletes queue dispatch receipts' docs/schemas/export-deletion.schema.json docs/EXPORT-CLEANUP-POLICY.md
doc NOTIFICATIONS.md .taskrail/notifications.jsonl 'notifications emit --dry --since <cursor>' 'policy set --allow-outbound-notifications' queue_dispatch_completed
doc POLICY-GATES.md 'allow_shell_adapter: true' 'allow_live_adapter_templates: false' 'allow_queue_dispatch: false' 'allow_outbound_notifications: false' 'dependency_gate: proof_ready' 'Human approval remains the final step'
doc MODEL-ADAPTER-TEMPLATES.md 'adapters template codex --dry --install' .taskrail/bundle/manifest.json 'policy set --allow-live-adapter-templates' docs/schemas/adapter-activation.schema.json
[[ -s "$repo/docs/EXPORT-CLEANUP-POLICY.md" ]] || fail "docs/EXPORT-CLEANUP-POLICY.md is missing"

# --- one task from start to approval ---------------------------------------------------------------------------------------
begin "tasks and context"
project verify-main
new "prove dry run" --check "proof exists" --max-minutes 1; first="$task"
new "queued second task" --max-minutes 1; second="$task"
[[ "$first" != "$second" ]] || fail "task ids should be unique"
ok tasks list --json
expect a="$first" b="$second" '{a, b} <= {r["id"] for r in d["tasks"]}'
ok tasks use "$first"
task="$first"; context
ok run --dry
refused "Unknown adapter" run --adapter unknown

begin "a worker runs and its result is verified"
# everything the later steps read is in the workspace before the proof
printf 'fake image bytes' > before-after.png
cat > github-issue.json <<'JSON'
{"number": 42, "html_url": "https://github.com/example/taskrail/issues/42", "title": "Ticket your friend to add the polish fix",
 "body": "- [ ] Button label is clearer\n- [ ] Proof packet is attached"}
JSON
new "prove controlled adapter execution" --agent-command "$writer result.txt done" --check-command "$exists result.txt" \
  --max-minutes 1 --max-no-progress-checkpoints 2
main_task="$task"
context
ok adapters add local-writer --command "$writer result.txt done"
ok adapters list
expect '"local-writer" in s'
if T adapters readiness local-writer --json; then fail "adapter readiness should require permission for queue dispatch"; fi
expect 'd["configured"] is True' 'd["ready"] is False' 'inside(d["command_source"])==".taskrail/adapters.json"' '"queue dispatch is disabled by policy" in d["blocking_reasons"]'
refused "strict verification did not pass" proof --check-acceptance --strict     # the worker has not run: result.txt is missing
ok run --adapter local-writer
expect '"Worker finished (exit 0). Not checked yet." in s'
present result.txt "the worker did not run"
ok proof --check-acceptance --strict
expect '"Verification: verified" in s'
present ".taskrail/task-artifacts/$main_task/proof.json" "no proof packet"

begin "review, dashboard and inspection"
ok review --json
expect '"total" in d["proof_summary"]["changed_files"]' '"diff" in d["proof_summary"]' 'd["proof_summary"]["artifacts"]["count"] >= 4' \
  'd["proof_summary"]["acceptance"]["total"]==1' 'd["proof_summary"]["acceptance"]["passed"]==1' 'd["proof_summary"]["media"]["total"]==0'
ok proof attach --screenshot before-after.png --label "before after" --note "demo evidence" --json
expect t="$main_task" 'd["task_id"]==t' 'd["media"]["type"]=="screenshot"' 'd["media"]["copied"] is False' 'd["media_count"]==1'
ok review
expect 'all(x in s for x in ("proof_summary:", "- changed_files:", "- diff:", "- artifacts:", "- acceptance:", "- media: 1 total, 1 screenshots"))'
ok status --json
expect 'd["goal"]=="prove controlled adapter execution"' 'd["approval"]=="pending"' 'd["last_run"]["return_code"]==0'
ok dashboard --json
expect t="$main_task" 'd["active_task"]["id"]==t' 'd["active_task"]["state"]=="proof_ready"' 'd["active_task"]["approval"]=="pending"' 'd["context"]["available"] is True' \
  'd["proof"]["exists"] is True' 'd["proof"]["review"]["checks"]["failed"]==0' 'd["queue"]["counts"]["approval_waiting"]==1' '"approve" in d["next_action"].lower()'
ok dashboard
expect 'all(x in s for x in ("project: verify-main", "proof: ready", "queue: runnable=", "next_action:"))'
absent .taskrail/queue.json "dashboard should not write queue state"
ok tasks show --json
expect t="$main_task" 'd["id"]==t' 'd["worker_role"]=="builder"' 'd["state"]=="proof_ready"' 'd["approval"]=="pending"' '"write.py" in d["adapter_command"]' \
  'd["budget"]["max_minutes"]==1.0' 'Path(d["path"]).exists()'
ok tasks show "$main_task"
expect 'all(x in s for x in ("adapter_command:", "acceptance_checks:", "stop_conditions:", "path:"))'
ok inspect --json
expect t="$main_task" 'd["task"]["id"]==t' 'd["context"]["included_count"] >= 1' '"total" in d["context"]["excluded"]' 'd["proof"]["policy_status"]=="pass"' \
  'd["proof"]["checks"]["failed"]==0' 'd["proof"]["approval"]=="pending"' 'd["proof"]["summary"]["acceptance"]["passed"]==1' 'd["proof"]["summary"]["artifacts"]["count"] >= 4' \
  'd["proof"]["summary"]["media"]["screenshots"]==1' 'Path(d["proof"]["summary"]["media"]["items"][0]["path"]).name=="before-after.png"' \
  'Path(d["proof"]["artifact_paths"]["proof_path"]).exists()' '"stdout_path" in d["proof"]["artifact_paths"]'
new "placeholder active for inspect by id" --max-minutes 1; placeholder="$task"
ok inspect --task "$main_task" --json
expect t="$main_task" 'd["task"]["id"]==t' 'd["proof"]["policy_status"]=="pass"' 'inside(d["context"]["path"])==f".taskrail/task-artifacts/{t}/context.json"'
[[ "$(active)" == "$placeholder" ]] || fail "inspect --task should not switch the active task"
ok tasks use "$main_task"
ok inspect
expect 'all(x in s for x in ("included_files:", "excluded_files:", "proof_policy: pass", "proof_summary:", "- media: 1 total, 1 screenshots", "artifact_paths:"))'
ok approvals list --json
expect t="$main_task" 'd["count"]==1' 'd["approvals"][0]["task_id"]==t' 'd["approvals"][0]["proof_policy_status"]=="pass"' 'd["approvals"][0]["checks"]["failed"]==0' \
  'd["approvals"][0]["approval"]=="pending"' 'Path(d["approvals"][0]["proof_path"]).exists()'
ok approvals list
expect 'all(x in s for x in ("approval_waiting: 1", "policy=pass", "proof:"))'
absent .taskrail/queue.json "approvals list should not write queue state"
ok review --strict
ok policy explain
expect '"proof policy status: pass" in s'

begin "GitHub issues stay local"
ok github issue import github-issue.json --json
expect 'd["goal"]=="Ticket your friend to add the polish fix"' 'd["acceptance_checks"]==2'
ok tasks use "$main_task"
ok github issue export --task "$main_task" --json
expect 'all(x in text(d["path"]) for x in ("## TaskRail Proof Summary", "Acceptance:", "Media evidence:", "Generated locally by TaskRail. No network post was attempted."))'
refused "out of scope" github issue import https://github.com/example/taskrail/issues/42

begin "approval: needed, bound to the work, stale approval refused"
refused "approval is not recorded" gate merge
new "placeholder active while approving by id" --max-minutes 1; placeholder="$task"
ok revise --task "$main_task" --by reviewer --note "one more pass" --json
expect t="$main_task" p="$placeholder" 'd["task_id"]==t' 'd["approval"]["status"]=="revision_requested"' 'd["active_task_id"]==p'
[[ "$(active)" == "$placeholder" ]] || fail "revise --task should not switch the active task"
ok queue status --json
expect t="$main_task" '[(r["approval"], r["state"]) for r in d["groups"]["runnable"] if r["id"]==t]==[("revision_requested",)*2]'
echo "written after the check" > late.txt
refused "stale" approve --task "$main_task" --by reviewer --note verified
rm late.txt
ok approve --task "$main_task" --by reviewer --note verified --json
expect t="$main_task" p="$placeholder" 'd["task_id"]==t' 'd["approval"]["status"]=="approved"' 'd["active_task_id"]==p'
[[ "$(active)" == "$placeholder" ]] || fail "approve --task should not switch the active task"
ok tasks use "$main_task"
ok gate merge
expect t="$main_task" 't in s' '"Gate passed for merge" in s'
echo "changed after the approval" >> result.txt
refused "no longer covers the current work" gate merge
printf done > result.txt
ok gate merge
refused "No deliverables are declared" gate publish     # and it is unsigned
ok export
expect 'tar(s.split("Wrote ", 1)[1].splitlines()[0].strip())'

begin "publication: signed approval of declared, present files only"
project verify-publish
key="SYNTHETIC-SEAL-KEY-not-a-real-secret-0001"
new "deliver a report" --deliverable report.txt --deliverable never.txt --check-command "$exists report.txt" --max-minutes 1
context
echo "the report" > report.txt
ok run --dry
refused "never.txt" proof --check-acceptance --strict
refused "never.txt" approve --by owner
new "deliver a report" --deliverable report.txt --check-command "$exists report.txt" --max-minutes 1
context
ok run --dry
ok proof --check-acceptance --strict
ok approve --by owner
ok gate merge
refused "unsigned" gate publish
export TASKRAIL_SEAL_KEY="$key"
refused "made without the signing key" gate publish
ok proof --check-acceptance --strict
ok approve --by owner
ok gate publish --file report.txt
expect '"nothing else: report.txt" in s'
echo "not declared" > other.txt
refused "Not in the approved set" gate publish --file other.txt
echo "changed" >> report.txt
refused "report.txt" gate publish
unset TASKRAIL_SEAL_KEY

begin "exports for sharing are redacted"
project verify-redaction
secret="sk-""FAKE0verify0not0a0real0key0123456789"
new "print a secret" --agent-command "echo harmless-marker $secret" --max-minutes 1
context
ok run --adapter shell
find .taskrail/task-artifacts -name stdout.txt -exec cat {} + | grep -F harmless-marker | grep -qF "$secret" || fail "the worker did not print the synthetic secret, so this step would prove nothing"
ok proof
ok export
expect secret="$secret" 'not [n for n, b in tar(s.split("Wrote ", 1)[1].splitlines()[0].strip()).items() if secret.encode() in b]' \
  'any(n.endswith("stdout.txt") and b"harmless-marker" in b for n, b in tar(s.split("Wrote ", 1)[1].splitlines()[0].strip()).items())'

# --- agents over MCP -------------------------------------------------------------------------------------------------------
begin "MCP: only a permitted worker and check start"
project verify-mcp
cp "$tmp/tools/write.py" worker.py
worker="\"$py\" worker.py mcp-result.txt x" check="$exists mcp-result.txt"
start=(new 'dict(goal="g", check_command=[check], max_tokens=1000, max_minutes=1)' context 'dict(repo=".")')
run='dict(dry=False, adapter="shell", command=worker)'
mcp worker="$worker" check="$check" "${start[@]}" run "$run"
expect 'not [t["name"] for t in rpc[1]["tools"] if "approve" in t["name"] or "authorize" in t["name"]]' \
  'replies[0][0] is False' 'replies[2][0] is True and "Not authorized" in replies[2][1]' 'len(replies)==3'
absent mcp-result.txt "a worker nobody permitted was started over MCP"
if TASKRAIL_CONTEXT=mcp T authorize --yes --command "$worker"; then fail "an agent could give itself permission"; fi
expect '"Refused" in s'
ok authorize --yes --command "$worker" --check "$check"
mcp worker="$worker" check="$check" "${start[@]}" run "$run" run 'dict(dry=False, adapter="shell", command=worker+" y")' proof '{}'
expect '[x[0] for x in replies]==[False, False, False, True, False]' '"Not authorized" in replies[3][1]' '"Verification: verified" in replies[4][1]'
[[ "$(cat mcp-result.txt)" == "x" ]] || fail "the permitted worker did not run exactly once"
echo "# changed" >> worker.py
mcp worker="$worker" run "$run"
expect 'replies[0][0] is True' '"changed since" in replies[0][1]'
ok authorize --revoke
[[ "$(cat mcp-result.txt)" == "x" ]] || fail "a changed worker was started"

# --- adapters, bundles, dependencies, notifications ------------------------------------------------------------------------
begin "adapters, bundles and policy"
cd "$tmp/verify-main"
ok policy set --disallow-shell-adapter
refused "disabled by policy" run --adapter shell --command "echo blocked"
ok run --adapter local-writer
bundle_reader="\"$py\" -c \"print(open('.taskrail/bundle/prompt.md', encoding='utf-8').read()[:80])\""
ok adapters add codex --command "$bundle_reader"
refused "bundle" run --adapter codex
if T adapters readiness codex --json; then fail "readiness should report the missing bundle"; fi
expect 'd["ready"] is False' 'd["bundle"]["required"] is True' 'len(d["bundle"]["missing"])==2' '"model adapter input bundle is missing" in d["blocking_reasons"]'
ok bundle create
present ".taskrail/task-artifacts/$main_task/bundle/manifest.json" "no bundle for the task"
present .taskrail/bundle/manifest.json "no active bundle"
ok bundle check
ok bundle show --prompt-chars 240
ok bundle show --json
expect 'd["manifest"]'
ok policy set --allow-queue-dispatch
ok adapters readiness codex --json
expect 'd["ready"] is True' 'd["configured"] is True' 'd["policy"]["allow_queue_dispatch"] is True' 'd["bundle"]["ready"] is True' 'd["blocking_reasons"]==[]'
ok adapters readiness codex
expect '"status: ready" in s' '"blocking reasons: none" in s'
refused "missing-adapter" adapters readiness missing-adapter --json
ok run --adapter codex
for name in codex gemini local-agent; do ok adapters template "$name" --dry --install; done
refused "policy" adapters template codex
ok policy set --allow-live-adapter-templates
ok adapters template codex
ok adapters template codex --install
ok adapters list --json
expect '"codex" in s' 'schema("adapter-activation") <= set(load(next(Path(".taskrail/adapter-activations").rglob("*.json"))))'
for name in codex gemini local-agent; do ok adapters template "$name" --dry --install; ok run --adapter "$name"; done

begin "dependencies"
ok proof --check-acceptance --strict
new "verify dependency role lane" --depends-on "$main_task" --role verifier --max-minutes 1; dependent="$task"
context
ok tasks list --json
expect t="$dependent" m="$main_task" '[(r["worker_role"], r["dependencies"], bool(r["blocked_by"])) for r in d["tasks"] if r["id"]==t]==[("verifier", [m], False)]'
ok run --dry
ok bundle create
ok bundle show --json
expect m="$main_task" 'd["manifest"]["worker_role"]=="verifier"' 'd["manifest"]["dependencies"]==[m]' '"Worker role: verifier" in d["prompt"]'
ok policy set --dependency-gate approved
refused "Dependency gate blocked" run --dry              # the policy changed, so the earlier approval is stale
ok tasks use "$main_task"
ok proof --check-acceptance --strict
ok approve --by reviewer
ok tasks use "$dependent"
ok run --dry
new "verify blocked dependency role lane" --depends-on "$dependent" --role reviewer --max-minutes 1; blocked="$task"
context
ok tasks list --json
expect t="$blocked" m="$dependent" '[(r["worker_role"], r["blocked_by"][0]["task_id"], r["blocked_by"][0]["required"]) for r in d["tasks"] if r["id"]==t]==[("reviewer", m, "approved")]'
refused "Dependency gate blocked" run --dry
ok queue status --json
expect 'all(d["counts"][k] >= 1 for k in ("blocked", "completed", "runnable"))'
present .taskrail/queue.json "queue status should write queue state"
ok queue next --json
[[ "$(active)" == "$(value 'd["selected"]["id"]')" ]] || fail "queue next should make the selected task active"

begin "notifications"
expect '{"task_proof_ready", "task_approval_waiting", "task_approved", "task_blocked"} <= {r["event"] for r in lines(".taskrail/notifications.jsonl")}'
ok notifications add telegram --command "echo would send" --disabled
ok notifications list --json
expect 'd["adapters"]["telegram"]["enabled"] is False'
present .taskrail/notification-adapters.json "no notification adapters file"
ok notifications emit --dry
expect 'd["dry"] is True' 'd["event_count"] >= 1' '"telegram" in d["adapters"]' 'd["enabled_adapters"]==[]'
cursor="$(value 'd["cursor"]')"
ok notifications emit --dry --since "$cursor"
expect 'd["event_count"]==0' 'd["events"]==[]'
refused "policy" notifications emit
ok notifications add local --command "\"$py\" -c \"import sys; print('sent', len(sys.stdin.read()))\"" --enabled
ok policy set --allow-outbound-notifications
ok notifications emit
expect '[(x["adapter"], x["return_code"], "sent" in x["stdout"]) for x in load(d["receipt_path"])["deliveries"]]==[("local", 0, True)]'

begin "queue plan"
ok adapters add plan-marker --command "$writer plan-executed.txt ran"
new "verify queue plan builder" --role builder --agent-command "$writer plan-executed.txt ran" --max-minutes 1; plan_builder="$task"
context
new "verify queue plan reviewer" --role reviewer --max-minutes 1; plan_reviewer="$task"
context
ok queue plan --dry --json
expect b="$plan_builder" r="$plan_reviewer" 'd["dry"] is True and d["will_execute"] is False' \
  '(lambda ids: ids.index(b) < ids.index(r))([i["task_id"] for i in d["items"]])' \
  '[(i["expected_adapter"]["name"], i["adapter_readiness"]["ready"], inside(i["adapter_readiness"]["command_source"]), i["adapter_readiness"]["blocking_reasons"], i["context"]["available"], i["proof_requirement"]) for i in d["items"] if i["task_id"]==b]==[("plan-marker", True, ".taskrail/adapters.json", [], True, "proof_packet")]'
ok queue plan --dry
expect '"plan-marker ready context" in s'
present .taskrail/queue-plan.json "no queue plan"
absent plan-executed.txt "a dry queue plan should not execute the worker"

# --- queue dispatch --------------------------------------------------------------------------------------------------------
begin "queue dispatch: dry run and receipt exports"
project verify-dispatch-dry
X=(queue dispatches exports)
ok "${X[@]}" list --json;             expect 'd["count"]==0 and d["exports"]==[]'
ok "${X[@]}" list;                    expect '"No queue dispatch export bundles." in s'
ok "${X[@]}" deletions list --json;   expect 'd["count"]==0 and d["deletions"]==[]'
ok "${X[@]}" deletions list;          expect '"No queue dispatch export deletion receipts." in s'
ok "${X[@]}" prune --dry-run --keep 2 --json
expect 'd["total_count"]==0' 'd["kept_export_paths"]==[]' 'd["prunable_export_paths"]==[]' 'd["will_delete"] is False'
new "verify queue dispatch dry run" --role builder --max-minutes 1
context
refused "disabled by policy" queue dispatch
ok queue dispatch --dry-run --json
receipt="$(value 'd["receipt_path"]')"; id="$(value 'Path(d["receipt_path"]).parent.name')"
expect t="$task" 'd["selected_task_id"]==t' 'd["adapter_mode"]=="dry-run"' 'd["return_code"]==0' 'd["will_execute_external_adapter"] is False' '"taskrail proof" in d["proof_next_hint"]'
expect p="$receipt" t="$task" 'schema("queue-dispatch") <= set(load(p))' 'inside(p).startswith(".taskrail/queue-dispatches/")' 'load(p)["receipt_path"]==p' \
  'inside(load(p)["plan_path"])==".taskrail/queue-plan.json"' 'load(p)["selected_task_id"]==t' 'load(p)["adapter_mode"]=="dry-run"' 'load(p)["return_code"]==0' 'load(p)["will_execute_external_adapter"] is False'
ok queue dispatches verify "$receipt" --json
expect 'd["status"]=="pass"' 'd["missing_path_keys"]==[]' '[r["key"] for r in d["checked_paths"]]==["receipt_path"]'
ok queue dispatches export "$receipt" --json
bundle="$(value 'd["export_path"]')"; file="$(value 'Path(d["export_path"]).name')"
expect p="$receipt" 'd["included_count"]==1' 'Path(d["export_path"]).parent.name=="exports"' 'd["export_sha256"]==sha(d["export_path"])' \
  '{inside(p), d["manifest_path"]} <= set(tar(d["export_path"]))' \
  '(lambda m: (m["dispatch_id"], m["integrity_status"], m["included_files"])==(d["dispatch_id"], "pass", d["included_files"]))(json.loads(tar(d["export_path"])[d["manifest_path"]]))'
ok "${X[@]}" list --json
expect i="$id" p="$bundle" 'd["count"]==1' 'd["exports"][0]["dispatch_id"]==i' 'd["exports"][0]["export_path"]==p' 'd["exports"][0]["filename"].startswith("queue-dispatch-")' 'd["exports"][0]["size_bytes"] > 0' '"T" in d["exports"][0]["modified_at"]'
ok "${X[@]}" show "$file" --json
expect i="$id" p="$bundle" 'd["export_path"]==p' 'd["dispatch_id"]==i' 'd["sha256"]==sha(p)' 'd["manifest_path"]' 'd["manifest"]["integrity_status"]=="pass"' 'd["included_count"]==d["manifest"]["included_count"]'
ok "${X[@]}" show "$bundle"
expect i="$id" p="$bundle" 'all(x in s for x in (f"dispatch: {i}", f"export: {p}", "sha256:", "manifest:", "included_files:"))'
refused "missing-export.tar.gz" "${X[@]}" show missing-export.tar.gz --json
ok "${X[@]}" prune --dry-run --keep 5 --json
expect p="$bundle" 'd["total_count"]==1' 'd["kept_export_paths"]==[p]' 'd["prunable_export_paths"]==[]'
ok "${X[@]}" prune --dry-run --keep 0 --json
expect p="$bundle" 'd["will_delete"] is False' 'd["kept_export_paths"]==[]' 'd["prunable_export_paths"]==[p]'
ok "${X[@]}" prune --dry-run --keep 0
expect p="$bundle" 'all(x in s for x in ("will_delete: false", "prunable: 1", f"  prune {p}"))'
present "$bundle" "a dry prune deleted the export"

begin "queue dispatch: deleting one export leaves a receipt"
refused "confirm-delete" "${X[@]}" delete "$bundle"
present "$bundle" "an unconfirmed delete removed the export"
ok "${X[@]}" delete "$bundle" --confirm-delete --json
deletion="$(value 'd["receipt_path"]')"; deletion_id="$(value 'd["deletion_id"]')"
expect i="$id" p="$bundle" f="$file" 'schema("export-deletion") <= set(d)' 'd["deleted"] is True' 'd["export_path"]==p' 'd["filename"]==f' 'd["dispatch_id"]==i' 'd["receipt_cleanup"] is False' \
  'd["confirmed"] is True' 'd["deleted_at"]' 'd["deletion_id"].startswith("export-delete-")' 'load(d["receipt_path"])==d'
expect i="$id" p="$bundle" r="$deletion" '[(x["data"]["export_path"], x["data"]["dispatch_id"], x["data"]["receipt_path"]) for x in lines(".taskrail/events.jsonl") if x["event"]=="queue_dispatch_export_deleted"]==[(p, i, r)]'
ok "${X[@]}" deletions list --json
expect i="$id" f="$file" r="$deletion" n="$deletion_id" '[(x["receipt_path"], x["filename"], x["dispatch_id"], x["deletion_id"]) for x in d["deletions"]]==[(r, f, i, n)]' 'd["count"]==1'
ok "${X[@]}" deletions list
expect f="$file" r="$deletion" 'all(x in s for x in ("deletions: 1", f"filename={f}", f"receipt={r}"))'
for name in "$deletion_id" "$deletion"; do
  ok "${X[@]}" deletions show "$name" --json
  expect i="$id" f="$file" r="$deletion" n="$deletion_id" 'd["deletion_id"]==n' 'd["receipt_path"]==r' 'd["filename"]==f' 'd["dispatch_id"]==i' 'd["receipt"]["receipt_path"]==r'
done
ok "${X[@]}" deletions show "$deletion_id"
expect f="$file" r="$deletion" n="$deletion_id" 'all(x in s for x in (f"deletion: {n}", f"filename: {f}", f"receipt: {r}"))'
ok "${X[@]}" deletions path "$deletion_id"
expect r="$deletion" 's.strip()==r'
ok "${X[@]}" deletions path "$deletion_id" --json
expect r="$deletion" n="$deletion_id" 'd["deletion_id"]==n' 'd["receipt_path"]==r'
refused "export-delete-missing" "${X[@]}" deletions show export-delete-missing --json
refused "export-delete-missing" "${X[@]}" deletions path export-delete-missing --json
absent "$bundle" "the export should be gone"
present "$receipt" "deleting an export must not delete the dispatch receipt"
refused "Unknown queue dispatch export" "${X[@]}" show "$bundle" --json
refused "No artifact paths recorded" queue dispatches artifacts "$receipt" --json   # a dry dispatch without proof has none

begin "queue dispatch: a configured worker"
project verify-dispatch-live
new "verify queue dispatch configured adapter" --role builder --agent-command "$writer live.txt ran" --max-minutes 1
context
ok policy set --allow-queue-dispatch
refused "adapter" queue dispatch --json                  # needs an explicitly configured adapter
absent live.txt "a worker without a configured adapter was started"
ok adapters add live-marker --command "$writer live.txt ran"
ok queue dispatch --preflight --json
expect t="$task" 'schema("queue-dispatch-preflight") <= set(d)' 'd["ready"] is True' 'd["would_dispatch"] is True' 'd["selected_task_id"]==t' 'd["expected_adapter"]["name"]=="live-marker"' \
  'd["adapter_readiness"]["ready"] is True' 'd["context"]["available"] is True' 'd["proof_requirement"]=="proof_packet"' 'd["blocking_reasons"]==[]' 'Path(d["plan_path"]).exists()' \
  'inside(d["plan_path"])==".taskrail/queue-plan.json"' 'inside(d["source_queue_path"])==".taskrail/queue.json"'
ok queue dispatch --preflight
expect 'all(x in s for x in ("preflight: ready", "plan: ", "would_dispatch: true"))'
absent .taskrail/queue-dispatches "preflight should not write dispatch receipts"
absent live.txt "preflight should not execute the worker"
ok queue dispatch --json
receipt="$(value 'd["receipt_path"]')"; id="$(value 'Path(d["receipt_path"]).parent.name')"
expect t="$task" 'd["selected_task_id"]==t' 'd["adapter_mode"]=="configured-adapter"' 'd["adapter_name"]=="live-marker"' 'd["return_code"]==0' 'd["final_return_code"]==0' 'd["proof_ran"] is False' \
  'd["status"]=="completed"' 'd["will_execute_external_adapter"] is True' 'd["artifact_path"]' '"taskrail proof" in d["proof_next_hint"]'
[[ "$(cat live.txt)" == "ran" ]] || fail "the worker did not run exactly once"
expect p="$receipt" t="$task" 'schema("queue-dispatch") <= set(load(p))' 'load(p)["receipt_path"]==p' 'load(p)["selected_task_id"]==t' 'load(p)["adapter_name"]=="live-marker"' 'load(p)["return_code"]==0' \
  'Path(load(p)["artifact_path"]).exists()' 'Path(load(p)["run_meta_path"]).exists()' 'inside(load(p)["command_source"])==".taskrail/adapters.json"'
ok queue dispatches artifacts "$receipt" --json
expect p="$receipt" t="$task" 'd["selected_task_id"]==t' 'd["adapter"]=="live-marker"' 'd["paths"]["receipt_path"]==p' 'all(Path(d["paths"][k]).exists() for k in ("artifact_path", "stdout_path", "stderr_path"))' 'd["paths"]["proof_path"] is None'
ok queue dispatches verify "$receipt" --json
expect 'd["status"]=="pass"' 'd["missing_path_keys"]==[]' '{r["key"] for r in d["checked_paths"]}=={"receipt_path", "artifact_path", "stdout_path", "stderr_path"}'
ok queue dispatches export "$receipt" --json
expect p="$receipt" 'd["export_sha256"]==sha(d["export_path"])' 'd["integrity"]["status"]=="pass"' '{inside(p), d["manifest_path"]} <= set(tar(d["export_path"]))' \
  '(lambda m: (m["dispatch_id"], m["integrity_status"], m["included_count"])==(d["dispatch_id"], "pass", d["included_count"]))(json.loads(tar(d["export_path"])[d["manifest_path"]]))'
ok queue dispatches export "$receipt"
expect 'all(x in s for x in ("export:", "sha256:", "included_files:"))'
ok "${X[@]}" list
expect i="$id" 'all(x in s for x in ("exports:", f"dispatch={i}", "path="))'
rm "$(value p="$receipt" 'load(p)["stdout_path"]')"
if T queue dispatches verify "$receipt" --json; then fail "a missing recorded file should fail the receipt check"; fi
expect 'd["status"]=="fail"' 'd["missing_path_keys"]==["stdout_path"]'
refused "stdout_path" queue dispatches export "$receipt" --json

begin "queue dispatch: a model worker needs its input bundle"
project verify-dispatch-model
new "verify queue dispatch model bundle gate" --role builder --agent-command "$bundle_reader" --max-minutes 1
context
ok policy set --allow-queue-dispatch
ok adapters add codex --command "$bundle_reader"
if T queue dispatch --preflight --json; then fail "preflight should fail without the bundle"; fi
expect 'd["ready"] is False' 'd["would_dispatch"] is False' 'd["expected_adapter"]["name"]=="codex"' 'd["adapter_readiness"]["bundle"]["required"] is True' \
  'len(d["adapter_readiness"]["bundle"]["missing"])==2' '"model adapter input bundle is missing" in d["blocking_reasons"]'
refused "model adapter input bundle is missing" queue dispatch --preflight
refused "bundle" queue dispatch --json

begin "queue dispatch: with proof"
project verify-dispatch-proof
new "verify queue dispatch proof success" --role builder --agent-command "$writer marker.txt ok" --check-command "$exists marker.txt" --max-minutes 1
context
ok policy set --allow-queue-dispatch
ok adapters add proof-marker --command "$writer marker.txt ok"
ok queue dispatch --proof --json
receipt="$(value 'd["receipt_path"]')"
expect t="$task" 'd["selected_task_id"]==t' 'd["proof_requested"] is True' 'd["proof_ran"] is True' 'd["proof_return_code"]==0' 'd["proof_policy_status"]=="pass"' 'd["proof_failing_check_count"]==0' \
  'd["approval_status"]=="pending"' 'd["final_return_code"]==0' 'Path(d["proof_path"]).exists()'
ok queue dispatches artifacts "$receipt" --json
expect p="$receipt" t="$task" 'd["selected_task_id"]==t' 'd["adapter"]=="proof-marker"' 'd["paths"]["receipt_path"]==p' 'all(Path(d["paths"][k]).exists() for k in ("artifact_path", "proof_path", "stdout_path", "stderr_path"))'
ok queue dispatches artifacts "$receipt"
expect 'all(x in s for x in ("artifact_path:", "proof_path:", "stdout_path:", "stderr_path:"))'
ok queue dispatches verify "$receipt"
expect '"integrity: pass" in s' '"checked_paths: 5" in s'
ok queue status --json
expect 'd["counts"]["approval_waiting"]==1' 'd["counts"]["runnable"]==0'
refused "No planned runnable tasks" queue dispatch --proof --json                 # waits for approval: not dispatched again
[[ "$(cat marker.txt)" == "ok" ]] || fail "a task that waits for approval was dispatched again"

begin "queue dispatch: failing proof"
project verify-dispatch-proof-fail
new "verify queue dispatch proof failure" --role builder --agent-command "echo ran" --check-command "$failing" --max-minutes 1
context
ok policy set --allow-queue-dispatch
ok adapters add proof-fail --command "echo ran"
if T queue dispatch --proof --json; then fail "a failing proof should make queue dispatch fail"; fi
receipt="$(value 'd["receipt_path"]')"
expect 'd["return_code"]==0' 'd["final_return_code"] != 0' 'd["proof_ran"] is True' 'd["proof_policy_status"]=="fail"' 'd["proof_failing_check_count"] > 0' 'd["approval_status"]=="pending"'
wanted='{"queue_dispatch_started", "queue_dispatch_completed", "queue_dispatch_proof_failed"}'
expect p="$receipt" t="$task" "$wanted <= {r['event'] for r in lines('.taskrail/notifications.jsonl') if r['task_id']==t}" \
  '[(x["data"]["receipt_path"], x["data"]["adapter_name"], x["data"]["return_code"], x["data"]["proof_status"]) for x in lines(".taskrail/notifications.jsonl") if x["task_id"]==t and x["event"]=="queue_dispatch_completed"]==[(p, "proof-fail", 0, "fail")]'
ok notifications emit --dry
expect t="$task" "$wanted <= {r['event'] for r in d['events'] if r['task_id']==t}"

begin "queue dispatch: history"
project verify-dispatch-history
D=(queue dispatches)
ok "${D[@]}" list --json;  expect 'd["count"]==0 and d["dispatches"]==[]'
ok "${D[@]}" prune --dry-run --keep 2 --json
expect 'd["total_count"]==0' 'd["kept_receipt_paths"]==[]' 'd["prunable_receipt_paths"]==[]' 'd["will_delete"] is False'
echo "already here" > input.txt
new "verify dispatch history dry" --role builder --check-command "$exists input.txt" --max-minutes 1; dry_task="$task"
context
ok queue dispatch --dry-run --proof --json; dry="$(value 'd["receipt_path"]')"
ok policy set --allow-queue-dispatch
new "verify dispatch history failed filter" --role builder --agent-command "echo fail" --check-command "$failing" --max-minutes 1; fail_task="$task"
context
ok adapters add history-fail --command "echo fail"
if T queue dispatch --proof --json; then fail "a failing proof should make queue dispatch fail"; fi
failed="$(value 'd["receipt_path"]')"
new "verify dispatch history live" --role builder --agent-command "$writer count.txt x" --max-minutes 1; live_task="$task"
context
ok adapters add history-marker --command "$writer count.txt x"
ok queue dispatch --json; live="$(value 'd["receipt_path"]')"; live_id="$(value 'Path(d["receipt_path"]).parent.name')"
ok "${D[@]}" list --json
expect l="$live" f="$failed" y="$dry" lt="$live_task" yt="$dry_task" '[r["receipt_path"] for r in d["dispatches"]]==[l, f, y]' 'd["count"]==3' \
  '[d["dispatches"][0][k] for k in ("selected_task_id", "adapter", "status", "final_return_code")]==[lt, "history-marker", "completed", 0]' \
  '[d["dispatches"][2][k] for k in ("selected_task_id", "adapter")]==[yt, "dry-run"]'
for name in "$live" "$live_id"; do
  ok "${D[@]}" show "$name" --json
  expect l="$live" lt="$live_task" 'd["receipt_path"]==l' 'd["receipt"]["selected_task_id"]==lt'
done
[[ "$(cat count.txt)" == "x" ]] || fail "reading the history ran the worker again"
only='[r["receipt_path"] for r in d["dispatches"]]'
ok "${D[@]}" list --task "$live_task" --json;                                              expect l="$live" "$only==[l]"
ok "${D[@]}" list --status failed --json;                                                  expect f="$failed" "$only==[f]"
ok "${D[@]}" list --proof-status pass --json;                                              expect y="$dry" "$only==[y]"
ok "${D[@]}" list --proof-status none --json;                                              expect l="$live" "$only==[l]"
ok "${D[@]}" list --task "$fail_task" --status failed --proof-status fail --json;          expect f="$failed" "$only==[f]"
ok "${D[@]}" list --task "$live_task" --proof-status fail --json;                          expect "$only==[]" 'd["count"]==0'
ok "${D[@]}" list --task "$fail_task" --status failed --proof-status fail
expect t="$fail_task" 'all(x in s for x in (f"filters: task={t}, status=failed, proof=fail", "dispatches: 1", "adapter=history-fail", "proof=fail"))'
ok "${D[@]}" list --task "$live_task" --proof-status fail
expect '"filters:" in s' '"No queue dispatch receipts match filters." in s'
ok "${D[@]}" show "$failed"
expect 'all(x in s for x in ("adapter: history-fail", "status: failed", "proof_status: fail", "artifact_path:", "proof_path:"))'
refused "dispatch-missing" "${D[@]}" artifacts dispatch-missing --json
ok "${D[@]}" prune --dry-run --keep 5 --json
expect l="$live" f="$failed" y="$dry" 'd["total_count"]==3' 'd["kept_receipt_paths"]==[l, f, y]' 'd["prunable_receipt_paths"]==[]'
ok "${D[@]}" prune --dry-run --keep 1 --json
expect l="$live" f="$failed" y="$dry" 'd["will_delete"] is False' 'd["kept_receipt_paths"]==[l]' 'd["prunable_receipt_paths"]==[f, y]'
ok "${D[@]}" prune --dry-run --keep 1
expect l="$live" f="$failed" 'all(x in s for x in ("will_delete: false", "prunable: 2", f"  keep {l}", f"  prune {f}"))'
for f in "$live" "$failed" "$dry"; do present "$f" "a dry prune deleted a receipt"; done

# --- stop conditions and failure --------------------------------------------------------------------------------------------
begin "stop conditions"
project verify-idle
new "detect no progress" --agent-command ":" --max-minutes 1 --max-no-progress-checkpoints 2
context
ok run --adapter shell
if T run --adapter shell; then fail "a second run without progress should stop"; fi
expect '"printed nothing several times in a row" in s'
project verify-kill
new "kill timeout" --agent-command "\"$py\" -c \"import time; time.sleep(20)\"" --max-minutes 0.005
context
began=$SECONDS
if T run --adapter shell; then fail "a run over its time limit should fail"; fi
expect '"Worker STOPPED: time limit" in s'
(( SECONDS - began < 15 )) || fail "the worker was not stopped at its time limit"
project verify-blocked
new "detect blocked" --agent-command "$failing" --max-minutes 1
context
if T run --adapter shell; then fail "a failing worker should make the run fail"; fi
expect '"Worker CRASHED (exit " in s'

begin "a failing check cannot be approved"
project verify-fail
new "detect failing acceptance" --check-command "$failing" --max-minutes 1
context
ok run --dry
if T proof --check-acceptance --strict; then fail "strict proof should fail on a failing check"; fi
expect '"Verification: failed" in s'
if T review --strict; then fail "strict review should fail on a failing check"; fi
ok review
refused "Cannot approve" approve --by reviewer
refused "Cannot approve" approve --by reviewer --accept-unverified --note "please"
refused "Blocked merge" gate merge
ok reject --by reviewer --note "needs revision" --json
expect 'd["approval"]["status"]=="rejected"' 'd["approval"]["note"]=="needs revision"'
ok queue status --json
expect 'd["counts"]["completed"]==1' '[(r["approval"], r["state"]) for r in d["groups"]["completed"]]==[("rejected", "rejected")]'

if [[ $with_tests -eq 1 ]]; then
  begin "unit suite of this checkout"
  cd "$repo"
  "$py" -m unittest discover -s tests
fi
echo "TaskRail verification passed (${SECONDS}s): $bin"
