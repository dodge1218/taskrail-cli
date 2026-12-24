# Workers that can work only inside an OpenShell sandbox

A check tells you afterwards whether the work is right. It does not limit what the worker can touch while it works. For tasks where that matters,
TaskRail can demand that the worker runs in an [OpenShell](https://github.com/NVIDIA/OpenShell) sandbox, and otherwise start nothing.

| Who | Does what |
|---|---|
| OpenClaw | makes a new sandbox for the worker's session, through its own OpenShell plugin, and runs the worker's commands in it |
| OpenShell | enforces the policy: which files can be read and written, which addresses can be reached |
| TaskRail | refuses to start if the setup is not the one you confirmed; copies the input files in; takes only the declared files out; keeps the record; deletes the sandbox; runs your checks |

## Set it up once

You need Linux, Docker, OpenShell with a running gateway, OpenClaw with its OpenShell plugin, and an approved worker
(`taskrail setup-openclaw --project .`, see [OPENCLAW.md](OPENCLAW.md)). Then, in the project folder:

```
taskrail isolate --policy policy.yaml --image your-image:1
```

It says what it will change and asks. It keeps its own copy of the policy, starts one empty sandbox to read back the policy that is really in force, and
adds an OpenClaw agent `boxed` that has no other place to work. A policy to start from: [openshell.yaml](../examples/openshell_assessment/policies/openshell.yaml).
The image needs `tar`, `ls`, a user `sandbox` and whatever the work needs.

`taskrail isolate --check` says whether an isolated worker could start now. `--always` makes it a rule for every new task of the project.
`--off` removes the setup.

## Use it

```
taskrail new "..." --deliverable report.json --check-command "python3 check.py" --isolation openshell
```

or, in OpenClaw's chat, say that you want the task done in the sandbox (`taskrail_do` and `taskrail_new` have the option `isolation`). Tasks without it
run as before. Nobody guesses which tasks are risky: you decide.

The option becomes part of the frozen task. Neither the agent nor the worker can take it out, and a different policy needs a new task.

## What is automatic, what you set up, what is only in the demonstration

| Automatic for a task with `--isolation openshell` | You set up once | Only in [the demonstration](../examples/openshell_assessment/) |
|---|---|---|
| a new sandbox for every worker start, deleted afterwards | OpenShell, Docker, the plugin, the image | the check that nothing left, with its server and its look into the containers from outside |
| refusal if the agent, the policy, the plugin settings or the tools are not the confirmed ones | the policy: TaskRail does not write or judge it | the opened policy and the runs without OpenShell |
| only files of the task go in, only declared files come out | `--always`, if you want it | |
| the policy's hash, OpenShell's log and what it refused in the task's record | | |

## When it does not start

"Isolation required, but not available" names the reason: OpenShell does not answer, the agent is not sandboxed, has tools that act outside the sandbox
(web pages, a browser, other agents), may use elevated commands, the plugin copies everything back (`mode: mirror`, OpenClaw's default), may hand over
credentials, or the policy file changed. TaskRail never falls back to a worker without the sandbox.

## What the verdict says

Three different things, kept apart:

1. **The work passed its checks.** Your check commands decide this.
2. **The worker's commands ran in a sandbox with this policy, and the files came from there.** The check `worker_in_openshell` decides this from the run's record
   (`isolation.json` and `openshell.log` in the run's folder). A missing, incomplete or changed record fails it.
3. **The run was secure.** TaskRail never says this.

Refused network connections and requests are listed from OpenShell's own log. Refused file accesses are not: OpenShell 0.1.12 does not log them.

## What it does not protect

- **Your checks run on this machine, not in the sandbox.** If a check executes a file the worker wrote (`pytest`, `npm test`), that code runs with your rights. Read the
  files first, or let the check only read them.
- What goes in can be read by the worker and sent to the model provider. Files with usual names for secrets (`.env`, `*.pem`, `id_rsa` ...) are left out; others are not recognised.
- The policy is as good as you write it. An allowed address can receive anything, unless the rule names the requests (`protocol: rest`,
  `enforcement: enforce`, `rules`); even then an allowed request can carry data in its address.
- The model and OpenClaw itself run outside the sandbox; so do agents without `--isolation`, your own agent in the chat included.
- Whether Docker, the kernel and OpenShell hold is up to them. TaskRail asks them and believes their answers.
- Programs of your own user account can change the setup, the permission and the record.
- Work done on this machine before you set `--always` keeps its verdict; `--always` counts for new starts and new tasks.
- If TaskRail is killed, the worker may go on in its sandbox; the next run or check of the task deletes the sandbox first.
- The plugin has one policy for one OpenClaw configuration. Projects that need different policies need separate OpenClaw profiles.

Tested with OpenClaw 2026.12.16 and OpenShell 0.1.12 on Linux. The checks before a start read OpenClaw's own answers; another version may answer in another form,
and then nothing starts.
