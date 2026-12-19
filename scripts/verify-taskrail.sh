#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$repo_root"

tmp_root="$(mktemp -d)"
trap 'rm -rf "$tmp_root"' EXIT

main_dir="$tmp_root/main"
dispatch_dry_dir="$tmp_root/dispatch-dry"
dispatch_live_dir="$tmp_root/dispatch-live"
dispatch_model_dir="$tmp_root/dispatch-model"
dispatch_proof_dir="$tmp_root/dispatch-proof"
dispatch_proof_fail_dir="$tmp_root/dispatch-proof-fail"
dispatch_history_dir="$tmp_root/dispatch-history"
idle_dir="$tmp_root/idle"
kill_dir="$tmp_root/kill"
blocked_dir="$tmp_root/blocked"
fail_dir="$tmp_root/fail"
mkdir -p "$main_dir" "$dispatch_dry_dir" "$dispatch_live_dir" "$dispatch_model_dir" "$dispatch_proof_dir" "$dispatch_proof_fail_dir" "$dispatch_history_dir" "$idle_dir" "$kill_dir" "$blocked_dir" "$fail_dir"

cd "$main_dir"
python3 -m taskrail.cli init --name verify-main
python3 -m taskrail.cli new "prove dry run" --check "proof exists" --max-minutes 1
first_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli new "queued second task" --max-minutes 1
second_task_id="$(cat .taskrail/active-task)"
if [[ "$first_task_id" == "$second_task_id" ]]; then
  echo "ERROR: task ids should be unique" >&2
  exit 1
fi
python3 -m taskrail.cli tasks list
python3 -m taskrail.cli tasks list --json >/dev/null
python3 -m taskrail.cli tasks use "$first_task_id"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
test -s ".taskrail/task-artifacts/$first_task_id/context.json"
python3 -m taskrail.cli run --dry

if python3 -m taskrail.cli run --adapter unknown; then
  echo "ERROR: unknown adapter should fail" >&2
  exit 1
fi

python3 -m taskrail.cli new "prove controlled adapter execution" \
  --agent-command "printf 'durable checkpoint\n'" \
  --check-command "test -s .taskrail/task.json" \
  --max-minutes 1 \
  --max-no-progress-checkpoints 2
controlled_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
test -s ".taskrail/task-artifacts/$controlled_task_id/context.json"
python3 -m taskrail.cli adapters add local-printf --command "printf 'durable checkpoint\n'"
python3 -m taskrail.cli adapters list
if python3 -m taskrail.cli adapters readiness local-printf --json; then
  echo "ERROR: adapter readiness should require queue dispatch policy permission" >&2
  exit 1
fi
local_readiness_json="$(python3 -m taskrail.cli adapters readiness local-printf --json || true)"
printf '%s' "$local_readiness_json" | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['configured'] is True; assert d['ready'] is False; assert d['command_source'].endswith('.taskrail/adapters.json'); assert 'queue dispatch is disabled by policy' in d['blocking_reasons']"
python3 -m taskrail.cli run --adapter local-printf
test -d ".taskrail/task-artifacts/$controlled_task_id/artifacts"
python3 -m taskrail.cli proof --check-acceptance --strict
test -s ".taskrail/task-artifacts/$controlled_task_id/proof.json"
python3 -m taskrail.cli review --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); s=d['proof_summary']; assert s['changed_files']['total'] >= 0; assert 'diff' in s; assert s['artifacts']['count'] >= 4; assert s['acceptance']['total']==1; assert s['acceptance']['passed']==1; assert s['media']['total']==0"
printf 'fake image bytes' > before-after.png
python3 -m taskrail.cli proof attach --screenshot before-after.png --label "before after" --note "demo evidence" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['task_id']=='$controlled_task_id'; assert d['media']['type']=='screenshot'; assert d['media']['copied'] is False; assert d['media_count']==1"
python3 -m taskrail.cli review | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'proof_summary:' in s; assert '- changed_files:' in s; assert '- diff:' in s; assert '- artifacts:' in s; assert '- acceptance:' in s; assert '- media: 1 total, 1 screenshots' in s"
python3 -m taskrail.cli status --json
python3 -m taskrail.cli dashboard --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['active_task']['id']=='$controlled_task_id'; assert d['active_task']['state']=='proof_ready'; assert d['active_task']['approval']=='pending'; assert d['context']['available'] is True; assert d['proof']['exists'] is True; assert d['proof']['review']['checks']['failed']==0; assert d['queue']['counts']['approval_waiting']==1; assert 'approve' in d['next_action'].lower()"
python3 -m taskrail.cli dashboard | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'project: verify-main' in s; assert 'proof: ready' in s; assert 'queue: runnable=' in s; assert 'next_action:' in s"
if [[ -e .taskrail/queue.json ]]; then
  echo "ERROR: dashboard should not write queue state" >&2
  exit 1
fi
python3 -m taskrail.cli tasks show --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); assert d['id']=='$controlled_task_id'; assert d['goal']=='prove controlled adapter execution'; assert d['worker_role']=='builder'; assert d['state']=='proof_ready'; assert d['approval']=='pending'; assert d['adapter_command']==\"printf 'durable checkpoint\\\\n'\"; assert d['budget']['max_minutes']==1.0; assert Path(d['path']).exists()"
python3 -m taskrail.cli tasks show "$controlled_task_id" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'adapter_command:' in s; assert 'acceptance_checks:' in s; assert 'stop_conditions:' in s; assert 'path:' in s"
python3 -m taskrail.cli inspect --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); assert d['task']['id']=='$controlled_task_id'; assert d['context']['included_count'] >= 1; assert d['context']['excluded']['total'] >= 0; assert d['proof']['policy_status']=='pass'; assert d['proof']['checks']['failed']==0; assert d['proof']['approval']=='pending'; assert d['proof']['summary']['acceptance']['passed']==1; assert d['proof']['summary']['artifacts']['count'] >= 4; assert d['proof']['summary']['media']['screenshots']==1; assert Path(d['proof']['summary']['media']['items'][0]['path']).name=='before-after.png'; assert Path(d['proof']['artifact_paths']['proof_path']).exists(); assert 'stdout_path' in d['proof']['artifact_paths']"
python3 -m taskrail.cli new "placeholder active for inspect by id" --max-minutes 1
inspect_placeholder_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli inspect --task "$controlled_task_id" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['task']['id']=='$controlled_task_id'; assert d['proof']['policy_status']=='pass'; assert '.taskrail/task-artifacts/$controlled_task_id/context.json' in d['context']['path']"
if [[ "$(cat .taskrail/active-task)" != "$inspect_placeholder_task_id" ]]; then
  echo "ERROR: inspect --task should not switch active task" >&2
  exit 1
fi
python3 -m taskrail.cli tasks use "$controlled_task_id"
python3 -m taskrail.cli inspect | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'included_files:' in s; assert 'excluded_files:' in s; assert 'proof_policy: pass' in s; assert 'proof_summary:' in s; assert '- media: 1 total, 1 screenshots' in s; assert 'artifact_paths:' in s"
python3 -m taskrail.cli approvals list --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); assert d['count']==1; row=d['approvals'][0]; assert row['task_id']=='$controlled_task_id'; assert row['proof_policy_status']=='pass'; assert row['checks']['failed']==0; assert row['approval']=='pending'; assert Path(row['proof_path']).exists()"
python3 -m taskrail.cli approvals list | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'approval_waiting: 1' in s; assert 'policy=pass' in s; assert 'proof:' in s"
if [[ -e .taskrail/queue.json ]]; then
  echo "ERROR: approvals list should not write queue state" >&2
  exit 1
fi
python3 -m taskrail.cli review --strict
python3 -m taskrail.cli policy explain
cat > github-issue.json <<'JSON'
{
  "number": 42,
  "html_url": "https://github.com/example/taskrail/issues/42",
  "title": "Ticket your friend to add the polish fix",
  "body": "- [ ] Button label is clearer\n- [ ] Proof packet is attached"
}
JSON
python3 -m taskrail.cli github issue import github-issue.json --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['goal']=='Ticket your friend to add the polish fix'; assert d['acceptance_checks']==2"
python3 -m taskrail.cli tasks use "$controlled_task_id"
python3 -m taskrail.cli github issue export --task "$controlled_task_id" --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); p=Path(d['path']); assert p.exists(); s=p.read_text(); assert '## TaskRail Proof Summary' in s; assert 'Acceptance:' in s; assert 'Media evidence:' in s; assert 'Generated locally by TaskRail. No network post was attempted.' in s"
if python3 -m taskrail.cli github issue import https://github.com/example/taskrail/issues/42; then
  echo "ERROR: github issue import should remain local-only" >&2
  exit 1
fi

if python3 -m taskrail.cli gate publish; then
  echo "ERROR: gate should block before approval" >&2
  exit 1
fi

python3 -m taskrail.cli new "placeholder active while approving by id" --max-minutes 1
placeholder_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli revise --task "$controlled_task_id" --by reviewer --note "one more pass" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['task_id']=='$controlled_task_id'; assert d['approval']['status']=='revision_requested'; assert d['active_task_id']=='$placeholder_task_id'"
if [[ "$(cat .taskrail/active-task)" != "$placeholder_task_id" ]]; then
  echo "ERROR: revise --task should not switch active task" >&2
  exit 1
fi
python3 -m taskrail.cli queue status --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); row=next(r for r in d['groups']['runnable'] if r['id']=='$controlled_task_id'); assert row['approval']=='revision_requested'; assert row['state']=='revision_requested'"
python3 -m taskrail.cli approve --task "$controlled_task_id" --by reviewer --note verified --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['task_id']=='$controlled_task_id'; assert d['approval']['status']=='approved'; assert d['active_task_id']=='$placeholder_task_id'"
if [[ "$(cat .taskrail/active-task)" != "$placeholder_task_id" ]]; then
  echo "ERROR: approve --task should not switch active task" >&2
  exit 1
fi
python3 -m taskrail.cli tasks use "$controlled_task_id"
python3 -m taskrail.cli gate publish
python3 -m taskrail.cli export
tar -tzf .taskrail/exports/*.tar.gz >/dev/null

python3 -m taskrail.cli policy set --disallow-shell-adapter
if python3 -m taskrail.cli run --adapter shell --command "printf blocked"; then
  echo "ERROR: shell adapter should be disabled by policy" >&2
  exit 1
fi
python3 -m taskrail.cli run --adapter local-printf

python3 -m taskrail.cli adapters add codex --command "python3 -c \"from pathlib import Path; print(Path('.taskrail/bundle/prompt.md').read_text()[:80])\""
if python3 -m taskrail.cli run --adapter codex; then
  echo "ERROR: codex adapter should require bundle files" >&2
  exit 1
fi
codex_missing_readiness_json="$(python3 -m taskrail.cli adapters readiness codex --json || true)"
printf '%s' "$codex_missing_readiness_json" | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['ready'] is False; assert d['bundle']['required'] is True; assert len(d['bundle']['missing']) == 2; assert 'model adapter input bundle is missing' in d['blocking_reasons']"
python3 -m taskrail.cli bundle create
test -s ".taskrail/task-artifacts/$controlled_task_id/bundle/manifest.json"
test -s ".taskrail/bundle/manifest.json"
python3 -m taskrail.cli bundle check
python3 -m taskrail.cli bundle show --prompt-chars 240
python3 -m taskrail.cli bundle show --json >/dev/null
python3 -m taskrail.cli policy set --allow-queue-dispatch
python3 -m taskrail.cli adapters readiness codex --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['ready'] is True; assert d['configured'] is True; assert d['policy']['allow_queue_dispatch'] is True; assert d['bundle']['ready'] is True; assert d['blocking_reasons'] == []"
python3 -m taskrail.cli adapters readiness codex | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'status: ready' in s; assert 'blocking reasons: none' in s"
if python3 -m taskrail.cli adapters readiness missing-adapter --json; then
  echo "ERROR: unknown adapter readiness should fail" >&2
  exit 1
fi
python3 -m taskrail.cli run --adapter codex
python3 -m taskrail.cli adapters template codex --dry --install
python3 -m taskrail.cli adapters template gemini --dry --install
python3 -m taskrail.cli adapters template local-agent --dry --install
if python3 -m taskrail.cli adapters template codex; then
  echo "ERROR: live adapter template should be disabled by policy" >&2
  exit 1
fi
python3 -m taskrail.cli policy set --allow-live-adapter-templates
python3 -m taskrail.cli adapters template codex
python3 -m taskrail.cli adapters template codex --install
python3 -m taskrail.cli adapters list --json >/dev/null
python3 -m taskrail.cli adapters template codex --dry --install
python3 -m taskrail.cli run --adapter codex
python3 -m taskrail.cli run --adapter gemini
python3 -m taskrail.cli run --adapter local-agent

python3 -m taskrail.cli new "verify dependency role lane" \
  --depends-on "$controlled_task_id" \
  --role verifier \
  --max-minutes 1
dependent_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli tasks list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); row=next(r for r in d['tasks'] if r['id']=='$dependent_task_id'); assert row['worker_role']=='verifier'; assert row['dependencies']==['$controlled_task_id']; assert not row['blocked_by']"
python3 -m taskrail.cli run --dry
python3 -m taskrail.cli bundle create
python3 -m taskrail.cli bundle show --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['manifest']['worker_role']=='verifier'; assert d['manifest']['dependencies']==['$controlled_task_id']; assert 'Worker role: verifier' in d['prompt']"
python3 -m taskrail.cli policy set --dependency-gate approved
python3 -m taskrail.cli run --dry

python3 -m taskrail.cli new "verify blocked dependency role lane" \
  --depends-on "$dependent_task_id" \
  --role reviewer \
  --max-minutes 1
blocked_dependency_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli tasks list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); row=next(r for r in d['tasks'] if r['id']=='$blocked_dependency_task_id'); assert row['worker_role']=='reviewer'; assert row['blocked_by'][0]['task_id']=='$dependent_task_id'; assert row['blocked_by'][0]['required']=='approved'"
if python3 -m taskrail.cli run --dry; then
  echo "ERROR: dependency gate should block unapproved dependency" >&2
  exit 1
fi
python3 -m taskrail.cli queue status --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['counts']['blocked'] >= 1; assert d['counts']['completed'] >= 1; assert d['counts']['runnable'] >= 1"
test -s .taskrail/queue.json
selected_task_id="$(python3 -m taskrail.cli queue next --json | python3 -c "import json,sys; print(json.load(sys.stdin)['selected']['id'])")"
test "$(cat .taskrail/active-task)" = "$selected_task_id"
python3 -c \
  "import json; from pathlib import Path; rows=[json.loads(line) for line in Path('.taskrail/notifications.jsonl').read_text().splitlines()]; events={row['event'] for row in rows}; assert {'task_proof_ready','task_approval_waiting','task_approved','task_blocked'} <= events"
python3 -m taskrail.cli notifications add telegram --command "python3 -c 'print(\"would send\")'" --disabled
python3 -m taskrail.cli notifications list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['adapters']['telegram']['enabled'] is False"
test -s .taskrail/notification-adapters.json
python3 -m taskrail.cli notifications emit --dry | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['dry'] is True; assert d['event_count'] >= 1; assert 'telegram' in d['adapters']; assert d['enabled_adapters'] == []"
notification_cursor="$(python3 -m taskrail.cli notifications emit --dry | python3 -c "import json,sys; print(json.load(sys.stdin)['cursor'])")"
python3 -m taskrail.cli notifications emit --dry --since "$notification_cursor" | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['event_count'] == 0; assert d['events'] == []"
if python3 -m taskrail.cli notifications emit; then
  echo "ERROR: outbound notification emission should be disabled by policy" >&2
  exit 1
fi
python3 -m taskrail.cli notifications add local --command "python3 -c 'import sys; data=sys.stdin.read(); print(\"sent\", len(data))'" --enabled
python3 -m taskrail.cli policy set --allow-outbound-notifications
python3 -m taskrail.cli notifications emit | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); p=Path(d['receipt_path']); assert p.exists(); r=json.loads(p.read_text()); assert r['deliveries'][0]['adapter']=='local'; assert r['deliveries'][0]['return_code']==0; assert 'sent' in r['deliveries'][0]['stdout']"
rm -f queue-plan-executed.txt
python3 -m taskrail.cli adapters add plan-marker --command "python3 -c 'from pathlib import Path; Path(\"queue-plan-executed.txt\").write_text(\"ran\")'"
python3 -m taskrail.cli new "verify queue plan builder" --role builder --agent-command "python3 -c 'from pathlib import Path; Path(\"queue-plan-executed.txt\").write_text(\"ran\")'" --max-minutes 1
queue_plan_builder_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli new "verify queue plan reviewer" --role reviewer --max-minutes 1
queue_plan_reviewer_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli queue plan --dry --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); ids=[i['task_id'] for i in d['items']]; assert d['dry'] is True and d['will_execute'] is False; assert '$queue_plan_builder_id' in ids and '$queue_plan_reviewer_id' in ids; assert ids.index('$queue_plan_builder_id') < ids.index('$queue_plan_reviewer_id'); item=next(i for i in d['items'] if i['task_id']=='$queue_plan_builder_id'); assert item['expected_adapter']['name']=='plan-marker'; assert item['adapter_readiness']['ready'] is True; assert item['adapter_readiness']['command_source'].endswith('.taskrail/adapters.json'); assert item['adapter_readiness']['blocking_reasons']==[]; assert item['context']['available'] is True; assert item['proof_requirement']=='proof_packet'"
python3 -m taskrail.cli queue plan --dry | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'plan-marker ready context' in s"
test -s .taskrail/queue-plan.json
if [[ -e queue-plan-executed.txt ]]; then
  echo "ERROR: queue dry plan should not execute adapter command" >&2
  exit 1
fi

cd "$dispatch_dry_dir"
python3 -m taskrail.cli init --name verify-dispatch-dry
python3 -m taskrail.cli queue dispatches exports list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==0 and d['exports']==[]"
python3 -m taskrail.cli queue dispatches exports list | python3 -c \
  "import sys; assert 'No queue dispatch export bundles.' in sys.stdin.read()"
python3 -m taskrail.cli queue dispatches exports deletions list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==0 and d['deletions']==[]"
python3 -m taskrail.cli queue dispatches exports deletions list | python3 -c \
  "import sys; assert 'No queue dispatch export deletion receipts.' in sys.stdin.read()"
python3 -m taskrail.cli queue dispatches exports prune --dry-run --keep 2 --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['total_count']==0; assert d['kept_export_paths']==[]; assert d['prunable_export_paths']==[]; assert d['will_delete'] is False"
python3 -m taskrail.cli new "verify queue dispatch dry run" --role builder --max-minutes 1
queue_dispatch_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
if python3 -m taskrail.cli queue dispatch; then
  echo "ERROR: non-dry queue dispatch should be disabled by policy" >&2
  exit 1
fi
queue_dispatch_json="$(python3 -m taskrail.cli queue dispatch --dry-run --json)"
queue_dispatch_receipt_path="$(printf '%s' "$queue_dispatch_json" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['selected_task_id']=='$queue_dispatch_task_id'; assert d['adapter_mode']=='dry-run'; assert d['return_code']==0; assert d['will_execute_external_adapter'] is False; assert 'taskrail proof' in d['proof_next_hint']; print(d['receipt_path'])")"
test -s "$queue_dispatch_receipt_path"
python3 -c \
  "import json; from pathlib import Path; p=Path('$queue_dispatch_receipt_path'); r=json.loads(p.read_text()); schema=json.loads(Path('$repo_root/docs/schemas/queue-dispatch.schema.json').read_text()); assert set(schema['required']) <= set(r); assert p.parts[-3:] and '.taskrail' in p.parts and 'queue-dispatches' in p.parts; assert r['receipt_path']==str(p); assert r['plan_path'].endswith('.taskrail/queue-plan.json'); assert r['selected_task_id']=='$queue_dispatch_task_id'; assert r['adapter_mode']=='dry-run'; assert r['return_code']==0; assert r['will_execute_external_adapter'] is False"
python3 -m taskrail.cli queue dispatches verify "$queue_dispatch_receipt_path" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['status']=='pass'; assert d['missing_path_keys']==[]; assert [row['key'] for row in d['checked_paths']]==['receipt_path']"
python3 -m taskrail.cli queue dispatches export "$queue_dispatch_receipt_path" --json | python3 -c \
  "import hashlib,json,sys,tarfile; from pathlib import Path; d=json.load(sys.stdin); assert d['included_count']==1; p=Path(d['export_path']); assert p.exists(); assert p.parent.name=='exports'; assert d['export_sha256']==hashlib.sha256(p.read_bytes()).hexdigest(); t=tarfile.open(p, 'r:gz'); names=set(t.getnames()); assert d['manifest_path'] in names; manifest=json.loads(t.extractfile(d['manifest_path']).read()); assert manifest['dispatch_id']==d['dispatch_id']; assert manifest['integrity_status']=='pass'; assert manifest['included_files']==d['included_files']; assert names=={str(Path('$queue_dispatch_receipt_path').relative_to(Path.cwd())), d['manifest_path']}"
python3 -m taskrail.cli queue dispatches exports list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); rows=d['exports']; assert d['count']==1; assert rows[0]['dispatch_id']=='$(basename "$(dirname "$queue_dispatch_receipt_path")")'; assert rows[0]['filename'].startswith('queue-dispatch-'); assert rows[0]['size_bytes'] > 0; assert 'T' in rows[0]['modified_at']"
queue_dispatch_export_path="$(python3 -m taskrail.cli queue dispatches exports list --json | python3 -c "import json,sys; print(json.load(sys.stdin)['exports'][0]['export_path'])")"
queue_dispatch_export_filename="$(basename "$queue_dispatch_export_path")"
python3 -m taskrail.cli queue dispatches exports show "$queue_dispatch_export_filename" --json | python3 -c \
  "import hashlib,json,sys; from pathlib import Path; d=json.load(sys.stdin); p=Path('$queue_dispatch_export_path'); assert d['export_path']=='$queue_dispatch_export_path'; assert d['dispatch_id']=='$(basename "$(dirname "$queue_dispatch_receipt_path")")'; assert d['sha256']==hashlib.sha256(p.read_bytes()).hexdigest(); assert d['manifest_path']; assert d['manifest']['integrity_status']=='pass'; assert d['included_count']==d['manifest']['included_count']"
python3 -m taskrail.cli queue dispatches exports show "$queue_dispatch_export_path" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'dispatch: $(basename "$(dirname "$queue_dispatch_receipt_path")")' in s; assert 'export: $queue_dispatch_export_path' in s; assert 'sha256:' in s; assert 'manifest:' in s; assert 'included_files:' in s"
if python3 -m taskrail.cli queue dispatches exports show missing-export.tar.gz --json; then
  echo "ERROR: missing dispatch export show should fail" >&2
  exit 1
fi
python3 -m taskrail.cli queue dispatches exports prune --dry-run --keep 5 --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['total_count']==1; assert d['kept_export_paths']==['$queue_dispatch_export_path']; assert d['prunable_export_paths']==[]"
python3 -m taskrail.cli queue dispatches exports prune --dry-run --keep 0 --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['will_delete'] is False; assert d['kept_export_paths']==[]; assert d['prunable_export_paths']==['$queue_dispatch_export_path']"
python3 -m taskrail.cli queue dispatches exports prune --dry-run --keep 0 | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'will_delete: false' in s; assert 'prunable: 1' in s; assert '  prune $queue_dispatch_export_path' in s"
test -s "$queue_dispatch_export_path"
python3 -m taskrail.cli queue dispatches exports delete "$queue_dispatch_export_path" --confirm-delete --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); p=Path(d['receipt_path']); schema=json.loads(Path('$repo_root/docs/schemas/export-deletion.schema.json').read_text()); assert set(schema['required']) <= set(d); assert d['deleted'] is True; assert d['export_path']=='$queue_dispatch_export_path'; assert d['filename']=='$queue_dispatch_export_filename'; assert d['dispatch_id']=='$(basename "$(dirname "$queue_dispatch_receipt_path")")'; assert d['receipt_cleanup'] is False; assert d['confirmed'] is True; assert d['deleted_at']; assert d['deletion_id'].startswith('export-delete-'); assert p.exists(); assert json.loads(p.read_text())==d"
queue_dispatch_export_delete_receipt="$(python3 -c "import json; from pathlib import Path; rows=[json.loads(line) for line in Path('.taskrail/events.jsonl').read_text().splitlines()]; events=[row for row in rows if row['event']=='queue_dispatch_export_deleted']; assert len(events)==1; data=events[0]['data']; assert data['export_path']=='$queue_dispatch_export_path'; assert data['dispatch_id']=='$(basename "$(dirname "$queue_dispatch_receipt_path")")'; print(data['receipt_path'])")"
test -s "$queue_dispatch_export_delete_receipt"
python3 -m taskrail.cli queue dispatches exports deletions list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); rows=d['deletions']; assert d['count']==1; assert rows[0]['receipt_path']=='$queue_dispatch_export_delete_receipt'; assert rows[0]['filename']=='$queue_dispatch_export_filename'; assert rows[0]['dispatch_id']=='$(basename "$(dirname "$queue_dispatch_receipt_path")")'; assert rows[0]['deletion_id'].startswith('export-delete-')"
python3 -m taskrail.cli queue dispatches exports deletions list | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'deletions: 1' in s; assert 'filename=$queue_dispatch_export_filename' in s; assert 'receipt=$queue_dispatch_export_delete_receipt' in s"
queue_dispatch_export_delete_id="$(python3 -m taskrail.cli queue dispatches exports deletions list --json | python3 -c "import json,sys; print(json.load(sys.stdin)['deletions'][0]['deletion_id'])")"
python3 -m taskrail.cli queue dispatches exports deletions show "$queue_dispatch_export_delete_id" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['deletion_id']=='$queue_dispatch_export_delete_id'; assert d['receipt_path']=='$queue_dispatch_export_delete_receipt'; assert d['filename']=='$queue_dispatch_export_filename'; assert d['dispatch_id']=='$(basename "$(dirname "$queue_dispatch_receipt_path")")'; assert d['receipt']['receipt_path']=='$queue_dispatch_export_delete_receipt'"
python3 -m taskrail.cli queue dispatches exports deletions show "$queue_dispatch_export_delete_receipt" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['deletion_id']=='$queue_dispatch_export_delete_id'; assert d['receipt_path']=='$queue_dispatch_export_delete_receipt'"
python3 -m taskrail.cli queue dispatches exports deletions show "$queue_dispatch_export_delete_id" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'deletion: $queue_dispatch_export_delete_id' in s; assert 'filename: $queue_dispatch_export_filename' in s; assert 'receipt: $queue_dispatch_export_delete_receipt' in s"
python3 -m taskrail.cli queue dispatches exports deletions path "$queue_dispatch_export_delete_id" | python3 -c \
  "import sys; assert sys.stdin.read().strip()=='$queue_dispatch_export_delete_receipt'"
python3 -m taskrail.cli queue dispatches exports deletions path "$queue_dispatch_export_delete_id" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['deletion_id']=='$queue_dispatch_export_delete_id'; assert d['receipt_path']=='$queue_dispatch_export_delete_receipt'"
if python3 -m taskrail.cli queue dispatches exports deletions show export-delete-missing --json; then
  echo "ERROR: missing dispatch export deletion receipt show should fail" >&2
  exit 1
fi
if python3 -m taskrail.cli queue dispatches exports deletions path export-delete-missing --json; then
  echo "ERROR: missing dispatch export deletion receipt path should fail" >&2
  exit 1
fi
if [[ -e "$queue_dispatch_export_path" ]]; then
  echo "ERROR: queue dispatch export delete should remove the export tarball" >&2
  exit 1
fi
test -s "$queue_dispatch_receipt_path"
if python3 -m taskrail.cli queue dispatches exports show "$queue_dispatch_export_path" --json; then
  echo "ERROR: deleted dispatch export should not be showable" >&2
  exit 1
fi
test -s "$repo_root/docs/EXPORT-CLEANUP-POLICY.md"
if python3 -m taskrail.cli queue dispatches artifacts "$queue_dispatch_receipt_path" --json; then
  echo "ERROR: dry dispatch without proof should not have artifact paths" >&2
  exit 1
fi

cd "$dispatch_live_dir"
python3 -m taskrail.cli init --name verify-dispatch-live
queue_dispatch_command="python3 -c 'from pathlib import Path; Path(\"queue-dispatch-live.txt\").write_text(\"ran\"); print(\"ran\")'"
python3 -m taskrail.cli new "verify queue dispatch configured adapter" --role builder --agent-command "$queue_dispatch_command" --max-minutes 1
queue_dispatch_live_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli policy set --allow-queue-dispatch
if python3 -m taskrail.cli queue dispatch --json; then
  echo "ERROR: non-dry queue dispatch should require an explicit configured adapter" >&2
  exit 1
fi
python3 -m taskrail.cli adapters add live-marker --command "$queue_dispatch_command"
python3 -m taskrail.cli queue dispatch --preflight --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); assert {'created_at','plan_path','source_queue_path','ready','would_dispatch','selected_task_id','goal','worker_role','expected_adapter','adapter_readiness','context','proof_requirement','blocking_reasons'} <= set(d); assert d['ready'] is True; assert d['would_dispatch'] is True; assert d['selected_task_id']=='$queue_dispatch_live_task_id'; assert d['expected_adapter']['name']=='live-marker'; assert d['adapter_readiness']['ready'] is True; assert d['context']['available'] is True; assert d['proof_requirement']=='proof_packet'; assert d['blocking_reasons']==[]; assert d['plan_path'].endswith('.taskrail/queue-plan.json'); assert Path(d['plan_path']).exists(); assert d['source_queue_path'].endswith('.taskrail/queue.json')"
test -s "$repo_root/docs/schemas/queue-dispatch-preflight.schema.json"
test -s "$repo_root/docs/QUEUE-DISPATCH-PREFLIGHT.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/QUEUE-DISPATCH-PREFLIGHT.md').read_text(); assert 'does not write a queue dispatch receipt' in s; assert 'does not run workers, proof, notifications' in s; assert 'docs/schemas/queue-dispatch-preflight.schema.json' in s"
test -s "$repo_root/docs/QUEUE-DISPATCH-RECEIPTS.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/QUEUE-DISPATCH-RECEIPTS.md').read_text(); assert 'docs/schemas/queue-dispatch.schema.json' in s; assert '.taskrail/queue-dispatches/<dispatch-id>/receipt.json' in s; assert 'artifact_path' in s and 'stdout_path' in s and 'stderr_path' in s; assert 'proof_requested' in s and 'proof_ran' in s; assert 'will_execute_external_adapter' in s"
test -s "$repo_root/docs/QUEUE-DISPATCH-EXPORTS.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/QUEUE-DISPATCH-EXPORTS.md').read_text(); assert 'queue dispatches export <dispatch-id-or-path>' in s; assert 'queue dispatches exports list' in s; assert 'queue dispatches exports show' in s; assert 'queue dispatches exports prune --dry-run --keep 10' in s; assert 'queue dispatches exports delete <export-path-or-filename> --confirm-delete' in s; assert 'queue dispatches exports deletions list' in s; assert 'queue dispatches exports deletions show <deletion-id-or-path>' in s; assert 'queue dispatches exports deletions path <deletion-id-or-path>' in s; assert 'never deletes queue dispatch receipts' in s; assert '.taskrail/export-deletions/<deletion-id>/receipt.json' in s; assert 'queue_dispatch_export_deleted' in s; assert 'docs/schemas/export-deletion.schema.json' in s; assert 'docs/EXPORT-CLEANUP-POLICY.md' in s; assert 'export_sha256' in s; assert 'included_files' in s; assert 'missing recorded file' in s"
test -s "$repo_root/docs/NOTIFICATIONS.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/NOTIFICATIONS.md').read_text(); assert '.taskrail/notifications.jsonl' in s; assert '.taskrail/notification-adapters.json' in s; assert 'notifications emit --dry --since <cursor>' in s; assert 'policy set --allow-outbound-notifications' in s; assert '.taskrail/notification-deliveries/<emit-id>/receipt.json' in s; assert 'queue_dispatch_completed' in s; assert 'Delivery receipts prove what TaskRail attempted locally' in s"
test -s "$repo_root/docs/POLICY-GATES.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/POLICY-GATES.md').read_text(); assert 'allow_shell_adapter: true' in s; assert 'allow_live_adapter_templates: false' in s; assert 'allow_queue_dispatch: false' in s; assert 'allow_outbound_notifications: false' in s; assert 'dependency_gate: proof_ready' in s; assert 'policy show' in s and 'policy explain' in s and 'policy set' in s; assert '--dependency-gate approved' in s; assert 'Human approval remains the final step' in s"
test -s "$repo_root/docs/MODEL-ADAPTER-TEMPLATES.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/MODEL-ADAPTER-TEMPLATES.md').read_text(); assert 'adapters template codex --dry --install' in s; assert 'adapters template gemini --dry --install' in s; assert 'adapters template local-agent --dry --install' in s; assert '.taskrail/bundle/manifest.json' in s and '.taskrail/bundle/prompt.md' in s; assert 'policy set --allow-live-adapter-templates' in s; assert '.taskrail/adapter-activations/' in s; assert 'docs/schemas/adapter-activation.schema.json' in s; assert 'human approval is recorded' in s"
test -s "$repo_root/docs/RELEASE-READINESS.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/docs/RELEASE-READINESS.md').read_text(); assert 'commit: ced538d' in s; assert 'worktree content later committed as: 553a821' in s; assert 'unit tests: 40 passed' in s; assert 'verifier: pass' in s; assert 'single-export cleanup' in s; assert '.taskrail/export-deletions/' in s; assert 'queue dispatch receipt deletion' in s; assert 'non-dry queue dispatch' in s; assert 'non-dry outbound notification emission' in s; assert 'non-dry live model adapter template installation' in s; assert 'v0.1.0' in s; assert 'local proof-of-concept CLI' in s"
test -s "$repo_root/CHANGELOG.md"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/CHANGELOG.md').read_text(); assert '## v0.1.0 Draft' in s; assert 'Original fresh-clone smoke commit:' in s and 'ced538d' in s; assert 'Latest export cleanup verification covered the' in s and '553a821' in s; assert 'Unit suite passed: 40 tests' in s; assert 'Single-export cleanup' in s; assert 'Export deletion receipts' in s; assert 'Bulk cleanup or queue dispatch receipt deletion' in s; assert 'Non-dry queue dispatch' in s; assert 'Hidden background workers' in s; assert 'tag' in s and 'v0.1.0' in s and 'maintainer approval' in s"
python3 -c \
  "from pathlib import Path; s=Path('$repo_root/README.md').read_text(); assert 'docs/QUEUE-DISPATCH-RECEIPTS.md' in s; assert 'docs/QUEUE-DISPATCH-EXPORTS.md' in s; assert 'docs/NOTIFICATIONS.md' in s; assert 'docs/POLICY-GATES.md' in s; assert 'docs/MODEL-ADAPTER-TEMPLATES.md' in s; assert 'docs/RELEASE-READINESS.md' in s; assert 'CHANGELOG.md' in s; assert 'docs/ADAPTER-CONTRACTS.md' in s; assert 'docs/schemas/' in s; assert 'No hidden background workers' in s; assert 'No credential storage' in s; assert 'human approval before protected actions' in s or 'recorded human approval' in s; assert 'one-screen terminal dashboard' in s; assert 'combined terminal inspection' in s; assert 'approval queue' in s; assert 'task spec viewer' in s; assert 'proof summary' in s; assert 'screenshot evidence' in s; assert 'GitHub issue import/export' in s; assert 'python3 -m taskrail.cli dashboard' in s; assert 'python3 -m taskrail.cli inspect' in s; assert 'python3 -m taskrail.cli inspect --task' in s; assert 'python3 -m taskrail.cli approvals list' in s; assert 'python3 -m taskrail.cli tasks show' in s; assert 'python3 -m taskrail.cli proof attach' in s; assert 'python3 -m taskrail.cli github issue import' in s; assert 'python3 -m taskrail.cli github issue export' in s; assert 'python3 -m taskrail.cli approve --task' in s; assert 'python3 -m taskrail.cli revise' in s; assert 'python3 -m taskrail.cli reject' in s; assert 'python3 -m taskrail.cli init' in s; assert 'python3 -m unittest discover -s tests -v' in s; assert 'bash scripts/verify-taskrail.sh' in s"
python3 -m taskrail.cli queue dispatch --preflight | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'preflight: ready' in s; assert 'plan: ' in s; assert 'would_dispatch: true' in s"
if [[ -d .taskrail/queue-dispatches ]]; then
  echo "ERROR: queue dispatch preflight should not write dispatch receipts" >&2
  exit 1
fi
if [[ -e queue-dispatch-live.txt ]]; then
  echo "ERROR: queue dispatch preflight should not execute adapter command" >&2
  exit 1
fi
queue_dispatch_live_json="$(python3 -m taskrail.cli queue dispatch --json)"
queue_dispatch_live_receipt_path="$(printf '%s' "$queue_dispatch_live_json" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d['selected_task_id']=='$queue_dispatch_live_task_id'; assert d['adapter_mode']=='configured-adapter'; assert d['adapter_name']=='live-marker'; assert d['return_code']==0; assert d['final_return_code']==0; assert d['proof_ran'] is False; assert d['status']=='completed'; assert d['will_execute_external_adapter'] is True; assert d['artifact_path']; assert 'taskrail proof' in d['proof_next_hint']; print(d['receipt_path'])")"
test -s "$queue_dispatch_live_receipt_path"
test -s queue-dispatch-live.txt
python3 -c \
  "import json; from pathlib import Path; p=Path('$queue_dispatch_live_receipt_path'); r=json.loads(p.read_text()); schema=json.loads(Path('$repo_root/docs/schemas/queue-dispatch.schema.json').read_text()); assert set(schema['required']) <= set(r); assert r['receipt_path']==str(p); assert r['plan_path'].endswith('.taskrail/queue-plan.json'); assert r['selected_task_id']=='$queue_dispatch_live_task_id'; assert r['adapter_name']=='live-marker'; assert r['return_code']==0; assert Path(r['artifact_path']).exists(); assert Path(r['run_meta_path']).exists(); assert '.taskrail/adapters.json' in r['command_source']"
python3 -m taskrail.cli queue dispatches artifacts "$queue_dispatch_live_receipt_path" --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); p=d['paths']; assert d['selected_task_id']=='$queue_dispatch_live_task_id'; assert d['adapter']=='live-marker'; assert p['receipt_path']=='$queue_dispatch_live_receipt_path'; assert Path(p['artifact_path']).exists(); assert Path(p['stdout_path']).exists(); assert Path(p['stderr_path']).exists(); assert p['proof_path'] is None"
python3 -m taskrail.cli queue dispatches verify "$queue_dispatch_live_receipt_path" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['status']=='pass'; assert d['missing_path_keys']==[]; assert {row['key'] for row in d['checked_paths']}=={'receipt_path','artifact_path','stdout_path','stderr_path'}"
python3 -m taskrail.cli queue dispatches export "$queue_dispatch_live_receipt_path" --json | python3 -c \
  "import hashlib,json,sys,tarfile; from pathlib import Path; d=json.load(sys.stdin); p=Path(d['export_path']); assert p.exists(); assert p.parent.name=='exports'; assert d['export_sha256']==hashlib.sha256(p.read_bytes()).hexdigest(); assert d['integrity']['status']=='pass'; t=tarfile.open(p, 'r:gz'); names=set(t.getnames()); assert str(Path('$queue_dispatch_live_receipt_path').relative_to(Path.cwd())) in names; assert d['manifest_path'] in names; manifest=json.loads(t.extractfile(d['manifest_path']).read()); assert manifest['dispatch_id']==d['dispatch_id']; assert manifest['integrity_status']=='pass'; assert manifest['included_count']==d['included_count']"
python3 -m taskrail.cli queue dispatches export "$queue_dispatch_live_receipt_path" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'export:' in s; assert 'sha256:' in s; assert 'included_files:' in s"
python3 -m taskrail.cli queue dispatches exports list | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'exports:' in s; assert 'dispatch=$(basename "$(dirname "$queue_dispatch_live_receipt_path")")' in s; assert 'path=' in s"
queue_dispatch_live_stdout_path="$(python3 -c "import json; from pathlib import Path; print(json.loads(Path('$queue_dispatch_live_receipt_path').read_text())['stdout_path'])")"
rm "$queue_dispatch_live_stdout_path"
if python3 -m taskrail.cli queue dispatches verify "$queue_dispatch_live_receipt_path" --json > live-missing-stdout.json; then
  echo "ERROR: missing recorded stdout path should fail dispatch receipt integrity" >&2
  exit 1
fi
python3 -c \
  "import json; from pathlib import Path; d=json.loads(Path('live-missing-stdout.json').read_text()); assert d['status']=='fail'; assert d['missing_path_keys']==['stdout_path']"
if python3 -m taskrail.cli queue dispatches export "$queue_dispatch_live_receipt_path" --json; then
  echo "ERROR: missing recorded stdout path should block dispatch receipt export" >&2
  exit 1
fi
test "$(cat queue-dispatch-live.txt)" = "ran"

cd "$dispatch_model_dir"
python3 -m taskrail.cli init --name verify-dispatch-model
model_dispatch_command="python3 -c 'from pathlib import Path; print(Path(\".taskrail/bundle/prompt.md\").read_text()[:40])'"
python3 -m taskrail.cli new "verify queue dispatch model bundle gate" --role builder --agent-command "$model_dispatch_command" --max-minutes 1
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli policy set --allow-queue-dispatch
python3 -m taskrail.cli adapters add codex --command "$model_dispatch_command"
if python3 -m taskrail.cli queue dispatch --preflight --json > model-preflight.json; then
  echo "ERROR: model queue dispatch preflight should fail without bundle files" >&2
  exit 1
fi
python3 -c \
  "import json; from pathlib import Path; d=json.loads(Path('model-preflight.json').read_text()); assert d['ready'] is False; assert d['would_dispatch'] is False; assert d['expected_adapter']['name']=='codex'; assert d['adapter_readiness']['bundle']['required'] is True; assert len(d['adapter_readiness']['bundle']['missing']) == 2; assert 'model adapter input bundle is missing' in d['blocking_reasons']"
model_preflight_text="$(python3 -m taskrail.cli queue dispatch --preflight || true)"
printf '%s' "$model_preflight_text" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'model adapter input bundle is missing' in s"
if python3 -m taskrail.cli queue dispatch --json; then
  echo "ERROR: model queue dispatch should require bundle files" >&2
  exit 1
fi

cd "$dispatch_proof_dir"
python3 -m taskrail.cli init --name verify-dispatch-proof
proof_dispatch_command="python3 -c 'from pathlib import Path; Path(\"proof-dispatch-marker.txt\").write_text(\"ok\"); print(\"ok\")'"
python3 -m taskrail.cli new "verify queue dispatch proof success" --role builder --agent-command "$proof_dispatch_command" --check-command "test -s proof-dispatch-marker.txt" --max-minutes 1
proof_dispatch_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli policy set --allow-queue-dispatch
python3 -m taskrail.cli adapters add proof-marker --command "$proof_dispatch_command"
proof_dispatch_json="$(python3 -m taskrail.cli queue dispatch --proof --json)"
proof_dispatch_receipt_path="$(printf '%s' "$proof_dispatch_json" | python3 -c "import json,sys; from pathlib import Path; d=json.load(sys.stdin); assert d['selected_task_id']=='$proof_dispatch_task_id'; assert d['proof_requested'] is True; assert d['proof_ran'] is True; assert d['proof_return_code']==0; assert d['proof_policy_status']=='pass'; assert d['proof_failing_check_count']==0; assert d['approval_status']=='pending'; assert d['final_return_code']==0; assert Path(d['proof_path']).exists(); print(d['receipt_path'])")"
test -s "$proof_dispatch_receipt_path"
python3 -m taskrail.cli queue dispatches artifacts "$proof_dispatch_receipt_path" --json | python3 -c \
  "import json,sys; from pathlib import Path; d=json.load(sys.stdin); p=d['paths']; assert d['selected_task_id']=='$proof_dispatch_task_id'; assert d['adapter']=='proof-marker'; assert p['receipt_path']=='$proof_dispatch_receipt_path'; assert Path(p['artifact_path']).exists(); assert Path(p['proof_path']).exists(); assert Path(p['stdout_path']).exists(); assert Path(p['stderr_path']).exists()"
python3 -m taskrail.cli queue dispatches artifacts "$proof_dispatch_receipt_path" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'artifact_path:' in s; assert 'proof_path:' in s; assert 'stdout_path:' in s; assert 'stderr_path:' in s"
python3 -m taskrail.cli queue dispatches verify "$proof_dispatch_receipt_path" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'integrity: pass' in s; assert 'checked_paths: 5' in s"
python3 -m taskrail.cli queue status --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['counts']['approval_waiting']==1; assert d['counts']['runnable']==0"
if python3 -m taskrail.cli queue dispatch --proof --json; then
  echo "ERROR: approval-waiting task should not be re-dispatched" >&2
  exit 1
fi

cd "$dispatch_proof_fail_dir"
python3 -m taskrail.cli init --name verify-dispatch-proof-fail
proof_fail_command="python3 -c 'print(\"ran\")'"
python3 -m taskrail.cli new "verify queue dispatch proof failure" --role builder --agent-command "$proof_fail_command" --check-command "sh -c 'echo fail >&2; exit 9'" --max-minutes 1
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli policy set --allow-queue-dispatch
python3 -m taskrail.cli adapters add proof-fail --command "$proof_fail_command"
if python3 -m taskrail.cli queue dispatch --proof --json > proof-fail-dispatch.json; then
  echo "ERROR: failing proof should make queue dispatch return nonzero" >&2
  exit 1
fi
proof_fail_task_id="$(cat .taskrail/active-task)"
proof_fail_receipt_path="$(python3 -c "import json; from pathlib import Path; d=json.loads(Path('proof-fail-dispatch.json').read_text()); print(d['receipt_path'])")"
python3 -c \
  "import json; from pathlib import Path; d=json.loads(Path('proof-fail-dispatch.json').read_text()); assert d['return_code']==0; assert d['final_return_code'] != 0; assert d['proof_ran'] is True; assert d['proof_policy_status']=='fail'; assert d['proof_failing_check_count'] > 0; assert d['approval_status']=='pending'"
python3 -c \
  "import json; from pathlib import Path; rows=[json.loads(line) for line in Path('.taskrail/notifications.jsonl').read_text().splitlines()]; events=[row['event'] for row in rows if row['task_id']=='$proof_fail_task_id']; assert 'queue_dispatch_started' in events; assert 'queue_dispatch_completed' in events; assert 'queue_dispatch_proof_failed' in events; completed=next(row for row in rows if row['task_id']=='$proof_fail_task_id' and row['event']=='queue_dispatch_completed'); assert completed['data']['receipt_path']=='$proof_fail_receipt_path'; assert completed['data']['adapter_name']=='proof-fail'; assert completed['data']['return_code']==0; assert completed['data']['proof_status']=='fail'"
python3 -m taskrail.cli notifications emit --dry | python3 -c \
  "import json,sys; d=json.load(sys.stdin); events=[row['event'] for row in d['events'] if row['task_id']=='$proof_fail_task_id']; assert 'queue_dispatch_started' in events; assert 'queue_dispatch_completed' in events; assert 'queue_dispatch_proof_failed' in events"

cd "$dispatch_history_dir"
python3 -m taskrail.cli init --name verify-dispatch-history
python3 -m taskrail.cli queue dispatches list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==0 and d['dispatches']==[]"
python3 -m taskrail.cli queue dispatches prune --dry-run --keep 2 --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['total_count']==0; assert d['kept_receipt_paths']==[]; assert d['prunable_receipt_paths']==[]; assert d['will_delete'] is False"
python3 -m taskrail.cli new "verify dispatch history dry" --role builder --max-minutes 1
history_dry_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
history_dry_json="$(python3 -m taskrail.cli queue dispatch --dry-run --proof --json)"
history_dry_receipt_path="$(printf '%s' "$history_dry_json" | python3 -c "import json,sys; print(json.load(sys.stdin)['receipt_path'])")"
python3 -m taskrail.cli policy set --allow-queue-dispatch
history_fail_command="python3 -c 'print(\"fail\")'"
python3 -m taskrail.cli new "verify dispatch history failed filter" --role builder --agent-command "$history_fail_command" --check-command "sh -c 'echo fail >&2; exit 9'" --max-minutes 1
history_fail_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli adapters add history-fail --command "$history_fail_command"
if python3 -m taskrail.cli queue dispatch --proof --json > history-fail-dispatch.json; then
  echo "ERROR: history failing proof dispatch should return nonzero" >&2
  exit 1
fi
history_fail_receipt_path="$(python3 -c "import json; from pathlib import Path; print(json.loads(Path('history-fail-dispatch.json').read_text())['receipt_path'])")"
history_command="python3 -c 'from pathlib import Path; p=Path(\"history-count.txt\"); n=int(p.read_text()) if p.exists() else 0; p.write_text(str(n+1)); print(\"ran\")'"
python3 -m taskrail.cli new "verify dispatch history live" --role builder --agent-command "$history_command" --max-minutes 1
history_live_task_id="$(cat .taskrail/active-task)"
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli adapters add history-marker --command "$history_command"
history_live_json="$(python3 -m taskrail.cli queue dispatch --json)"
history_live_receipt_path="$(printf '%s' "$history_live_json" | python3 -c "import json,sys; print(json.load(sys.stdin)['receipt_path'])")"
python3 -m taskrail.cli queue dispatches list --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); rows=d['dispatches']; assert d['count']==3; assert rows[0]['receipt_path']=='$history_live_receipt_path'; assert rows[0]['selected_task_id']=='$history_live_task_id'; assert rows[0]['adapter']=='history-marker'; assert rows[0]['status']=='completed'; assert rows[0]['final_return_code']==0; assert rows[1]['receipt_path']=='$history_fail_receipt_path'; assert rows[2]['receipt_path']=='$history_dry_receipt_path'; assert rows[2]['selected_task_id']=='$history_dry_task_id'; assert rows[2]['adapter']=='dry-run'"
python3 -m taskrail.cli queue dispatches show "$history_live_receipt_path" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['receipt_path']=='$history_live_receipt_path'; assert d['receipt']['selected_task_id']=='$history_live_task_id'"
history_live_dispatch_id="$(python3 -c "from pathlib import Path; print(Path('$history_live_receipt_path').parent.name)")"
python3 -m taskrail.cli queue dispatches show "$history_live_dispatch_id" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['receipt_path']=='$history_live_receipt_path'"
test "$(cat history-count.txt)" = "1"
python3 -m taskrail.cli queue dispatches list --task "$history_live_task_id" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==1; assert d['dispatches'][0]['receipt_path']=='$history_live_receipt_path'"
python3 -m taskrail.cli queue dispatches list --status failed --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==1; assert d['dispatches'][0]['receipt_path']=='$history_fail_receipt_path'"
python3 -m taskrail.cli queue dispatches list --proof-status pass --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); rows=d['dispatches']; assert len(rows)==1 and rows[0]['receipt_path']=='$history_dry_receipt_path'"
python3 -m taskrail.cli queue dispatches list --proof-status none --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); paths=[row['receipt_path'] for row in d['dispatches']]; assert '$history_live_receipt_path' in paths"
python3 -m taskrail.cli queue dispatches list --task "$history_fail_task_id" --status failed --proof-status fail --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==1; assert d['dispatches'][0]['receipt_path']=='$history_fail_receipt_path'"
python3 -m taskrail.cli queue dispatches list --task "$history_live_task_id" --proof-status fail --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['count']==0 and d['dispatches']==[]"
python3 -m taskrail.cli queue dispatches list --task "$history_fail_task_id" --status failed --proof-status fail | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'filters: task=$history_fail_task_id, status=failed, proof=fail' in s; assert 'dispatches: 1' in s; assert 'adapter=history-fail' in s; assert 'proof=fail' in s"
python3 -m taskrail.cli queue dispatches list --task "$history_live_task_id" --proof-status fail | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'filters:' in s; assert 'No queue dispatch receipts match filters.' in s"
python3 -m taskrail.cli queue dispatches show "$history_fail_receipt_path" | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'adapter: history-fail' in s; assert 'status: failed' in s; assert 'proof_status: fail' in s; assert 'artifact_path:' in s; assert 'proof_path:' in s"
if python3 -m taskrail.cli queue dispatches artifacts dispatch-missing --json; then
  echo "ERROR: missing dispatch artifacts lookup should fail" >&2
  exit 1
fi
python3 -m taskrail.cli queue dispatches prune --dry-run --keep 5 --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['total_count']==3; assert d['kept_receipt_paths']==['$history_live_receipt_path','$history_fail_receipt_path','$history_dry_receipt_path']; assert d['prunable_receipt_paths']==[]"
python3 -m taskrail.cli queue dispatches prune --dry-run --keep 1 --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['will_delete'] is False; assert d['kept_receipt_paths']==['$history_live_receipt_path']; assert d['prunable_receipt_paths']==['$history_fail_receipt_path','$history_dry_receipt_path']"
python3 -m taskrail.cli queue dispatches prune --dry-run --keep 1 | python3 -c \
  "import sys; s=sys.stdin.read(); assert 'will_delete: false' in s; assert 'prunable: 2' in s; assert '  keep $history_live_receipt_path' in s; assert '  prune $history_fail_receipt_path' in s"
test -s "$history_live_receipt_path"
test -s "$history_fail_receipt_path"
test -s "$history_dry_receipt_path"

cd "$idle_dir"
python3 -m taskrail.cli init
python3 -m taskrail.cli new "detect no progress" --agent-command ":" --max-minutes 1 --max-no-progress-checkpoints 2
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli run --adapter shell
if python3 -m taskrail.cli run --adapter shell; then
  echo "ERROR: looping should return nonzero" >&2
  exit 1
fi

cd "$kill_dir"
python3 -m taskrail.cli init
python3 -m taskrail.cli new "kill timeout" --agent-command "python3 -c 'import time; time.sleep(1)'" --max-minutes 0.001
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
if python3 -m taskrail.cli run --adapter shell; then
  echo "ERROR: killed should return nonzero" >&2
  exit 1
fi

cd "$blocked_dir"
python3 -m taskrail.cli init
python3 -m taskrail.cli new "detect blocked" --agent-command "sh -c 'echo nope >&2; exit 7'" --max-minutes 1
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
if python3 -m taskrail.cli run --adapter shell; then
  echo "ERROR: blocked should return nonzero" >&2
  exit 1
fi

cd "$fail_dir"
python3 -m taskrail.cli init
python3 -m taskrail.cli new "detect failing acceptance" --check-command "sh -c 'echo fail >&2; exit 9'" --max-minutes 1
python3 -m taskrail.cli context --repo "$repo_root" --max-file-bytes 1000000
python3 -m taskrail.cli run --dry
if python3 -m taskrail.cli proof --check-acceptance --strict; then
  echo "ERROR: strict proof should fail on failing acceptance check" >&2
  exit 1
fi
if python3 -m taskrail.cli review --strict; then
  echo "ERROR: strict review should fail on failing acceptance check" >&2
  exit 1
fi
python3 -m taskrail.cli review
if python3 -m taskrail.cli approve --by reviewer; then
  echo "ERROR: approve should refuse failing proof" >&2
  exit 1
fi
python3 -m taskrail.cli reject --by reviewer --note "needs revision" --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['approval']['status']=='rejected'; assert d['approval']['note']=='needs revision'"
python3 -m taskrail.cli queue status --json | python3 -c \
  "import json,sys; d=json.load(sys.stdin); assert d['counts']['completed']==1; row=d['groups']['completed'][0]; assert row['approval']=='rejected'; assert row['state']=='rejected'"

cd "$repo_root"
python3 -m unittest discover -s tests -v
python3 -m compileall taskrail
for f in docs/schemas/*.json; do
  python3 -m json.tool "$f" >/dev/null
done
echo "TaskRail verification passed."
