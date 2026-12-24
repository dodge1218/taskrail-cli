# TaskRail roadmap

This is a plan, not a promise: items can change, move or be dropped, and no dates are set.

## What's next for TaskRail?

### Intelligent delegation

Predict when handing work to another agent will actually save time or money, accounting for coordination overhead, retries and verification.

- **Today:** the [parallel workers example](examples/lanes/) has a fixed rule that compares the context a worker saves with the cost of starting it.
- **Planned:** bring this into TaskRail itself, and add time, retries and verification to the prediction.

### Context optimization

Integrate lessons from my earlier project, ContextClaw, to determine which information agents should retain, cache, summarize or discard between turns.

- **Today:** TaskRail's router can shorten long command output and keep the full text, and TaskRail can [read ContextClaw usage receipts](docs/OPENCLAW.md) for accounting.
- **Planned:** decide what to keep between turns. TaskRail does not manage another agent's context window today.

### Distributed execution

Coordinate workloads across available computers and cloud resources based on hardware availability, cost and deadlines.

- **Today:** the router can run a command-line worker on another computer over SSH if you [configure it](docs/PROVIDERS.md), and `taskrail capacity` can recommend how many workers to run on this computer.
- **Planned:** choose among computers and cloud resources by free hardware, cost and deadline.

### Subscription-aware scheduling

Account for usage resets, expiring credits and free inference allowances when deciding where and when to run work.

- **Today:** optional [economic routing](docs/RESOURCES.md) orders the workers you configured by free capacity, subscription allowance and reset time, and expiring credits, where that data is known.
- **Planned:** also decide when to run, for example by waiting for a reset, and cover more providers.

### Live orchestration dashboard

Visualize agent activity, resource consumption, spending and verification results in real time.

- **Today:** `taskrail dashboard` prints one snapshot of the active task, queue and proof in the terminal, and `taskrail resources report` shows recorded usage and spending.
- **Planned:** one live view that updates while agents work.

### Community savings

Launch voluntary savings reporting and a public dashboard tracking progress toward our $200 million annual savings goal.

- **Today:** `taskrail report` previews a savings report on your computer. Sharing is opt-in and off by default. There is no public reporting service, so an approved report stays in a local folder unless you configure an endpoint yourself. A dashboard page can be built from local data only.
- **Planned:** a public service and dashboard, still voluntary. The [counting rules](docs/impact/METHODOLOGY.md) are public.
- **The $200 million is a goal, not a result.** The local preview compares it with cumulative savings; measuring progress as an annual figure is still to be done.

### Agent Resource Economics

Publish reproducible research into optimizing the cost, speed and quality of independently verified AI work.

- **Today:** [our results](docs/RESEARCH.md), including negative ones, and the [benchmark format](benchmarks/README.md) are in this repository.
- **Planned:** larger and more varied tasks, measurements of speed, and results repeated by other people.

## Help shape it

Bug reports, adapters and benchmark results are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).
