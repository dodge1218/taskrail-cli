#!/usr/bin/env python3
"""Wrap Codex, Claude or OpenClaw CLI workers so TaskRail can record token usage.

Usage:
    taskrail-usage-wrap --format codex|claude|openclaw -- <worker command...>

The wrapper runs the worker command without a shell, streams the worker's stdout to our
stdout line by line, leaves stderr connected to our stderr, and watches stdout for usage
metadata. If TASKRAIL_USAGE_FILE is set, the wrapper writes a JSON object like:

    {"tokens": N, "input": I, "cached": C, "output": O, "source": "codex|claude|openclaw"}

One convention for all CLIs: `input` counts ALL input tokens including cache reads and cache writes, `cached` is the
cache-read part of `input`, and `tokens` = input + output. (Codex reports input that way already; Claude and
OpenClaw report cache reads and writes separately, so they are added in here.) When the CLI reports cache writes, `cache_write` (also a
part of `input`) and, for Claude, `cache_write_1h` (the part of `cache_write` with a one-hour lifetime) are added. (Before 0.2.1 Codex cache reads were counted twice in `tokens`.)

Budget handling is best-effort for CLI workers: unlike taskrail-router, this wrapper
cannot stop a model call before it starts. If TASKRAIL_MAX_TOKENS is set and observed usage
crosses that limit while streaming, the wrapper terminates the child process, writes usage,
prints "STOPPED: task token budget exceeded" to stderr, and exits 3. A worker's use is not known in advance, so it
reserves all that is left of the limit, and a second one started meanwhile in the same run is refused (exit 3).
`--max-tokens N` reserves and allows only N, so that several can run at the same time.

How soon usage is visible depends on the CLI:
- claude (`-p --output-format stream-json --verbose`): every assistant event carries that API
  call's usage, so the wrapper can stop mid-run; overshoot is at most one API call. With
  `--output-format json` usage only arrives at the end.
- codex (`exec --json`): usage arrives in `turn.completed` at the end of the run, so a single
  run cannot be stopped early; the usage is still recorded and TaskRail refuses the next run
  once the task budget is spent.
- openclaw (`agent --json`): one JSON document at the end of the turn, so the same limit as codex. It covers the turn of
  that agent; sessions the agent starts itself are not in it.

If no usage can be read, no usage file is written and TaskRail records the run as unreported, not as free. If only a part can
be read (a turn failed, a count was unreadable, the worker was cut off), the known part is written and the run is marked as a lower
bound. Several wrapped workers in one run add up (taskrail/usagefile.py).
"""

from __future__ import annotations

import argparse
import codecs
import io
import json
import os
import selectors
import struct
import subprocess
import sys
import threading
from typing import Any


def _proctree():
    """taskrail.proctree, also when this file is run directly as a script (same fallback as _boundary)."""
    try:
        from . import proctree
        return proctree
    except ImportError:
        import importlib.util, pathlib
        spec = importlib.util.spec_from_file_location("_taskrail_proctree", pathlib.Path(__file__).with_name("proctree.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def _boundary():
    """taskrail.boundary, also when this file is run directly as a script."""
    try:
        from . import boundary
        return boundary
    except ImportError:
        import importlib.util, pathlib
        spec = importlib.util.spec_from_file_location("_taskrail_boundary", pathlib.Path(__file__).with_name("boundary.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def _usagefile():
    """taskrail.usagefile, also when this file is run directly as a script."""
    try:
        from . import usagefile
        return usagefile
    except ImportError:
        import importlib.util, pathlib
        spec = importlib.util.spec_from_file_location("_taskrail_usagefile", pathlib.Path(__file__).with_name("usagefile.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def _money():
    """taskrail.money, also when this file is run directly as a script."""
    try:
        from . import money
        return money
    except ImportError:
        import importlib.util, pathlib
        spec = importlib.util.spec_from_file_location("_taskrail_money", pathlib.Path(__file__).with_name("money.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


LEFTOVER_GRACE_S = 2.0
ENDED = "; noticed only when the worker's turn had already ended"
OPENCLAW_OUTPUT_MAX = 16 * 1024 * 1024


def _as_int(value: Any) -> int:
    """A token count from the worker's output; anything that cannot be one counts as 0 (see _impossible)."""
    return int(value) if _is_count(value) else 0


def _impossible(value: Any) -> bool:
    """An infinite, undefined or absurdly large count. It is never published as a measurement, and it stops the worker at its limit."""
    if isinstance(value, str):
        return value.strip().isdigit() and len(value.strip()) > 15
    return isinstance(value, (int, float)) and (value != value or value > 10**15)


def _is_count(value: Any) -> bool:
    if _impossible(value):
        return False
    if isinstance(value, str):
        return value.strip().isascii() and value.strip().isdigit()
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 and value == int(value)


def _write_1h(usage: dict[str, Any]) -> int:
    split = usage.get("cache_creation")
    return _as_int(split.get("ephemeral_1h_input_tokens")) if isinstance(split, dict) else 0


REQUIRED = ("input_tokens", "output_tokens", "input", "output")  # without one of them the rest is a lower bound
CLAUDE_COUNTS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


class UsageTracker:
    def __init__(self, source: str) -> None:
        self.source = source
        self.models: set[str] = set()  # named by the CLI itself
        self.seen = False
        self.input_tokens = 0
        self.cached_tokens = 0
        self.cache_write = 0
        self.cache_write_1h = 0
        self.output_tokens = 0
        self._event_index = -1
        self._codex_turn_input = 0
        self._codex_turn_cached = 0
        self._codex_turn_write = 0
        self._codex_turn_output = 0
        self._openclaw_text: list[str] = []
        self._openclaw_size = 0
        self.waiting = False
        self._claude_calls: dict[str, tuple[int, ...]] = {}  # message id -> (input, cached, output, write, write 1h)
        self.unsplit = False  # tokens of an unknown kind (input or output): counted, but they have no price
        self.unreadable = False  # a usage record was there, but a count in it was not a count
        self.impossible = False  # one of them was infinite, undefined or absurdly large
        self._open = 0  # started pieces of work whose usage has not arrived

    def total(self) -> int:
        """For the limit: an impossible count is above every limit."""
        return self.counted() + (10**15 if self.impossible else 0)

    def counted(self) -> int:
        return self.input_tokens + self.output_tokens  # input already includes cached

    def complete(self) -> bool:
        """False when nothing was reported, or when what was reported is known to be too low."""
        return self.seen and not self.unreadable and self._open <= 0

    def _readable(self, usage: dict[str, Any], *keys: str) -> bool:
        """Whether the record holds any count. One that is there but is not a count makes the total a lower bound, never a zero."""
        given = [usage[k] for k in keys if usage.get(k) is not None]
        good = [v for v in given if _is_count(v)]
        self.impossible = self.impossible or any(_impossible(v) for v in given)
        if len(good) < len(given) or not good or (usage.get("total") is None and any(usage.get(k) is None for k in keys if k in REQUIRED)):
            self.unreadable = True
        return bool(good)

    def payload(self) -> dict[str, Any]:
        return {
            "tokens": self.counted(),
            "input": self.input_tokens,
            "cached": self.cached_tokens,
            "output": self.output_tokens,
            "source": self.source,
            **({"cache_write": self.cache_write} if self.cache_write else {}),
            **({"cache_write_1h": self.cache_write_1h} if self.cache_write_1h else {}),
        }

    def _update_if_newer(self, event_index: int, *, input_tokens: int, cached_tokens: int, output_tokens: int,
                         cache_write: int = 0, cache_write_1h: int = 0) -> None:
        if event_index < self._event_index:
            return
        self._event_index = event_index
        self.seen = True
        self.input_tokens = input_tokens
        self.cached_tokens = cached_tokens
        self.output_tokens = output_tokens
        self.cache_write = cache_write
        self.cache_write_1h = cache_write_1h

    def finish(self) -> None:
        """OpenClaw prints one JSON document over many lines: read it when the output has ended."""
        if self.source != "openclaw" or self._openclaw_size > OPENCLAW_OUTPUT_MAX:
            return
        text = "".join(self._openclaw_text)
        usage: Any = None
        for start in (i for i, c in enumerate(text[:20_000]) if c == "{" and (i == 0 or text[i - 1] == "\n")):  # log lines may come first
            try:
                doc = json.JSONDecoder().raw_decode(text, start)[0]
                meta = (doc.get("result") or doc)["meta"]["agentMeta"]
                # The turn was given up to wait (sessions_yield ends it), and no follow-up turn is in this report: the gateway would wake the agent later.
                self.waiting = "sessions_yield" in ((meta.get("terminalReceipt") or {}).get("successfulToolNames") or []) and "followUpPayloads" not in doc
                usage = meta["usage"]
                self._model(meta.get("model"))
                break
            except (ValueError, RecursionError, KeyError, TypeError, AttributeError):
                continue
        if not isinstance(usage, dict) or not self._readable(usage, "input", "output", "cacheRead", "cacheWrite", "total"):
            return
        cached, write = _as_int(usage.get("cacheRead")), _as_int(usage.get("cacheWrite"))
        inp, outp = _as_int(usage.get("input")) + cached + write, _as_int(usage.get("output"))
        self.unsplit = _as_int(usage.get("total")) > inp + outp
        inp += max(0, _as_int(usage.get("total")) - inp - outp)  # a total with no or an incomplete split: all of it counts, the rest as input
        self._update_if_newer(self._event_index + 1, input_tokens=inp, cached_tokens=cached, output_tokens=outp, cache_write=write)

    def _model(self, name: Any) -> None:
        if isinstance(name, str) and name and not name.startswith("<"):  # Claude Code names its own messages "<synthetic>"
            self.models.add(name.rsplit("/", 1)[-1])

    def ingest(self, raw_line: str, event_index: int) -> None:
        if self.source == "openclaw":
            self._openclaw_size += len(raw_line)
            if self._openclaw_size <= OPENCLAW_OUTPUT_MAX:
                self._openclaw_text.append(raw_line)
            return
        line = raw_line.strip()
        if not line:
            return
        try:
            event = json.loads(line)
        except (ValueError, RecursionError) as exc:
            if not isinstance(exc, json.JSONDecodeError) and '"usage"' in line:  # valid JSON with a number too long to parse, or absurd nesting
                self.impossible = self.unreadable = True
            return
        if not isinstance(event, dict):
            return
        if self.source == "codex":
            self._ingest_codex(event, event_index)
        else:
            self._ingest_claude(event, event_index)

    def _ingest_codex(self, event: dict[str, Any], event_index: int) -> None:
        if event.get("type") == "turn.started":
            self._open += 1
        if event.get("type") == "turn.completed":
            usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
            if not self._readable(usage, "input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens"):
                return
            self._open -= 1 if self._open else 0
            self._codex_turn_input += _as_int(usage.get("input_tokens"))
            self._codex_turn_cached += _as_int(usage.get("cached_input_tokens"))
            self._codex_turn_write += _as_int(usage.get("cache_write_input_tokens"))
            self._codex_turn_output += _as_int(usage.get("output_tokens"))
            self._update_if_newer(
                event_index,
                input_tokens=self._codex_turn_input,
                cached_tokens=self._codex_turn_cached,
                output_tokens=self._codex_turn_output,
                cache_write=self._codex_turn_write,
            )
            return
        payload = event.get("payload")
        if event.get("type") != "event_msg" or not isinstance(payload, dict):
            return
        if payload.get("type") != "token_count":
            return
        info = payload.get("info")
        if not isinstance(info, dict):
            return
        total_usage = info.get("total_token_usage")
        if not isinstance(total_usage, dict) or not self._readable(total_usage, "input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens"):
            return
        self._update_if_newer(
            event_index,
            input_tokens=_as_int(total_usage.get("input_tokens")),
            cached_tokens=_as_int(total_usage.get("cached_input_tokens")),
            output_tokens=_as_int(total_usage.get("output_tokens")),
            cache_write=_as_int(total_usage.get("cache_write_input_tokens")),
        )

    def _ingest_claude(self, event: dict[str, Any], event_index: int) -> None:
        message = event.get("message")
        if event.get("type") == "assistant" and isinstance(message, dict):
            self._model(message.get("model"))
        if event.get("type") == "assistant" and isinstance(message, dict) and isinstance(message.get("usage"), dict):
            # stream-json: one event per content block; blocks of one API call share message.id
            u = message["usage"]
            if not self._readable(u, *CLAUDE_COUNTS):
                return
            self._open = 1  # until the result event: a stream that is cut off has a call in flight
            self._claude_calls[str(message.get("id") or f"event-{event_index}")] = (
                _as_int(u.get("input_tokens")) + _as_int(u.get("cache_creation_input_tokens")) + _as_int(u.get("cache_read_input_tokens")),
                _as_int(u.get("cache_read_input_tokens")),
                _as_int(u.get("output_tokens")),
                _as_int(u.get("cache_creation_input_tokens")),
                _write_1h(u),
            )
            calls = self._claude_calls.values()
            self._update_if_newer(
                event_index,
                input_tokens=sum(c[0] for c in calls),
                cached_tokens=sum(c[1] for c in calls),
                output_tokens=sum(c[2] for c in calls),
                cache_write=sum(c[3] for c in calls),
                cache_write_1h=sum(c[4] for c in calls),
            )
            return
        if event.get("type") != "result" or not isinstance(event.get("usage"), dict):
            return
        usage = event["usage"]
        if not self._readable(usage, *CLAUDE_COUNTS):
            return
        input_tokens = _as_int(usage.get("input_tokens")) + _as_int(usage.get("cache_creation_input_tokens")) + _as_int(usage.get("cache_read_input_tokens"))
        cached_tokens = _as_int(usage.get("cache_read_input_tokens"))
        output_tokens = _as_int(usage.get("output_tokens"))
        if self._claude_calls and input_tokens + output_tokens < self.counted():
            return  # an error result may carry zeros: calls that were already reported stay counted, as a lower bound
        self._open = 0
        self._update_if_newer(
            event_index,
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            output_tokens=output_tokens,
            cache_write=_as_int(usage.get("cache_creation_input_tokens")),
            cache_write_1h=_write_1h(usage),
        )


def write_usage_file(tracker: UsageTracker, reporter: Any) -> None:
    if tracker.impossible and not tracker.counted():
        reporter.reject()
    elif tracker.seen:
        reporter.report(tracker.payload())


def _lines(stream, gave_up):
    """The worker's output line by line, until it ends. Once `gave_up` is set, only what is waiting at that moment: a process
    that could not be found may hold the output open, and write to it, for ever."""
    if os.name == "nt":  # the Job Object stops every process, so the output always ends
        yield from stream
        return
    import fcntl
    import termios
    text, rest = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8")("replace"), True), ""
    ready = selectors.DefaultSelector()
    ready.register(stream, selectors.EVENT_READ)
    left = None
    while left is None or left > 0:
        if left is None and gave_up.is_set():
            left = struct.unpack("i", fcntl.ioctl(stream.fileno(), termios.FIONREAD, bytes(4)))[0]
            continue
        if left is None and not ready.select(0.2):
            continue
        chunk = os.read(stream.fileno(), min(65536, left or 65536))
        left = None if left is None else left - len(chunk)
        *whole, rest = (rest + text.decode(chunk, final=not chunk)).split("\n")
        for line in whole:
            yield line + "\n"
        if not chunk:
            break
    ready.close()
    rest += text.decode(b"", final=True)
    if rest:
        yield rest


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", choices=["codex", "claude", "openclaw"], required=True)
    parser.add_argument("--max-tokens", type=int, help="reserve and allow only this many tokens of what is left for the run")
    parser.add_argument("--max-usd", type=_money().amount, help="reserve and allow only this many dollars of what is left for the run")
    parser.add_argument("--model", help="the model the command uses, for its price (default: what the CLI reports, or --model/-m in the command)")
    parser.add_argument("--billing", choices=["api", "subscription"], help="how the CLI is paid for; TaskRail cannot see it and says 'not known' without this")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command and args.command[0] == "--":
        args.command = args.command[1:]
    if not args.command:
        parser.error("missing worker command after --")
    return args


def named_model(args: argparse.Namespace) -> str | None:
    """The model named to the wrapper or in the worker's command line."""
    return args.model or _money().named_model(args.command, short=args.format != "openclaw")  # `openclaw agent -m` is the message


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    m = _money()
    max_tokens_env = os.environ.get("TASKRAIL_MAX_TOKENS")
    reporter, cash = _usagefile().Reporter(os.environ.get("TASKRAIL_USAGE_FILE")), m.Reporter(os.environ.get("TASKRAIL_USAGE_FILE"))
    outer = os.environ.pop(_usagefile().CHILD_RESULT, None)  # not for the worker: only this process knows

    def tell(result: str) -> None:
        if outer:
            try:
                with open(outer, "w", encoding="utf-8") as f:
                    f.write(result)
            except OSError as exc:
                print(f"note: the router was not told about the usage ({exc})", file=sys.stderr)

    def nothing_started() -> None:
        """No model was used: a measured zero, also for the router that started this wrapper."""
        try:
            reporter.clear()
            cash.clear()
            tell("nothing")
        except OSError as exc:
            print(f"note: the usage file cannot be written ({exc})", file=sys.stderr)
    try:
        args = parse_args(argv or sys.argv[1:])
    except SystemExit:
        nothing_started()
        raise
    tracker = UsageTracker(args.format)
    run_limit = int(max_tokens_env) if max_tokens_env else None  # the limit is for the whole run

    boundary = _boundary()  # a wrapped CLI is a worker: no signing credential reaches it
    boundary.ignore_current_directory_for_programs()
    command = list(args.command)
    resolved = boundary.which(command[0])  # Windows: codex/claude are .cmd shims Popen won't find without a shell
    if resolved:
        command[0] = resolved
    try:
        command = boundary.launchable(command)
    except boundary.BatchArgument as exc:
        print(exc, file=sys.stderr)
        nothing_started()
        return 2
    tree = _proctree().Tree()  # before the launch, so descendants whose parent has already exited are still known
    model, max_usd = named_model(args), m.limit()
    run_usd = max_usd  # shared by all workers of the run
    if args.max_usd is not None:
        share = max(0, m.micro(args.max_usd))
        max_usd = share if run_usd is None else min(share, run_usd)
    if max_usd is not None:
        price = m.price(model) if model else None
        # OpenClaw names its model with its usage, at the end of the turn; before that no limit could stop it anyway
        why = "name the model (taskrail-usage-wrap --model NAME)" if not model and args.format != "openclaw" else \
            f"no price is known for model {model}; add it to usd_per_1m in router.json" if model and not price else None
        least = m.micro(m.MIN_START_TOKENS * price["in"] / 1e6) if price else 0
        if why:
            why = f"cannot price this worker: {why}"
        elif max_usd < least:
            why = f"task dollar budget: {m.usd(max_usd)} is left, and starting this CLI costs about {m.usd(least)} or more"
        if why:
            print(f"STOPPED: {why}; nothing was started", file=sys.stderr)
            nothing_started()
            return 3

    priced = False

    def count_money() -> bool:
        """Report the dollars so far. True: over the limit, or no longer countable while there is one."""
        nonlocal priced
        dollars = None if tracker.impossible or tracker.unsplit else m.cost(tracker.models or {model}, tracker.payload())
        priced = dollars is not None
        if not priced:
            return max_usd is not None
        cash.spent(dollars, args.billing or "unknown", "+".join(sorted(tracker.models or {model})))
        return max_usd is not None and (m.micro(dollars) > max_usd or run_usd is not None and m.micro(dollars) + cash.already() > run_usd)

    try:  # the last step before the launch: from there on tokens may be spent; the mark goes when all of them are counted
        max_tokens = reporter.admit(run_limit, args.max_tokens)
        try:
            got = cash.admit(run_usd, max_usd if args.max_usd is not None else None)
            if run_usd is not None:
                max_usd = got  # not what the run may use: another worker may hold a part of it
                if got < least:
                    cash.done()
                    raise OverflowError(f"task dollar budget: {m.usd(got)} is free, and starting this CLI costs about {m.usd(least)} or more")
        except BaseException:
            reporter.done()
            raise
    except OverflowError as exc:
        print(f"STOPPED: {exc}; nothing was started", file=sys.stderr)
        nothing_started()
        return 3
    except OSError as exc:
        print(f"error: token use cannot be recorded ({exc}); nothing was started", file=sys.stderr)
        nothing_started()
        return 2
    try:
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=None, text=True, encoding="utf-8", errors="replace", bufsize=1,
                                env=boundary.child_env("worker", extra=reporter.child_holds(cash)), **tree.popen_kwargs())
    except Exception:  # it did not start
        nothing_started()
        raise
    try:
        tree.attach(proc)
    except BaseException:  # it must not run without its limit. It did start: the mark and the reservation stay
        proc.kill()
        tree.kill()
        raise

    assert proc.stdout is not None
    keep = (os.environ.get("TASKRAIL_KEEP_BACKGROUND") or "").strip().lower() in ("1", "true", "yes")  # as in shell.run_tree
    drained, gave_up = threading.Event(), threading.Event()
    stopped: list = []

    def stop_leftovers() -> None:  # the worker has exited, but something it started holds the output open: do not wait for that for ever
        proc.wait()
        if not drained.wait(LEFTOVER_GRACE_S):
            stopped.extend(tree.kill())
            if not drained.wait(LEFTOVER_GRACE_S):
                gave_up.set()
    watcher = threading.Thread(target=stop_leftovers, daemon=True)
    if not keep:
        watcher.start()
    budget_exceeded = False
    too_expensive = False
    event_index = 0
    try:
        for line in _lines(proc.stdout, gave_up):
            sys.stdout.write(line)
            sys.stdout.flush()
            tracker.ingest(line, event_index)
            if tracker.seen or tracker.impossible:
                write_usage_file(tracker, reporter)
                too_expensive = count_money()
                if too_expensive or max_tokens is not None and (tracker.total() > max_tokens or run_limit is not None and tracker.total() + reporter.already() > run_limit or reporter.over()):
                    budget_exceeded = True
                    break
            event_index += 1
    except BaseException:  # nobody is counting any more: a worker must not go on without its limit
        tree.kill()
        raise
    finally:
        drained.set()
        if not budget_exceeded:
            proc.stdout.close()

    if budget_exceeded:
        tree.kill()
        proc.stdout.close()
        write_usage_file(tracker, reporter)
        if args.format == "codex" and tracker.complete():  # its usage comes at the end of a turn: no call was cut off
            reporter.done()
            if priced:
                cash.done()
            tell("tokens usd" if priced else "tokens")
        ended = ENDED if args.format == "codex" and tracker.complete() else ""
        unpriced = f"STOPPED: cannot price this worker: no price is known for what it used ({', '.join(sorted(tracker.models)) or model}); add it to usd_per_1m in router.json"
        print((unpriced if not priced and not tracker.impossible else "STOPPED: task dollar budget exceeded" + ended) if too_expensive else "STOPPED: task token budget exceeded" + ended, file=sys.stderr)
        return 3

    return_code = proc.wait()
    if not keep:
        watcher.join()  # its stopping closed the output: without waiting, this process could end before saying so
        stopped.extend(tree.kill())  # nothing the worker started outlives it
    tracker.finish()
    write_usage_file(tracker, reporter)
    late_stop = tracker.seen and count_money() and priced  # OpenClaw: the first count comes now
    if gave_up.is_set():
        reporter.lose()  # what that process still uses is not seen
        cash.lose()
    elif tracker.complete():
        reporter.done()
        if priced:  # without a price for all of it the mark stays: the cost is unknown
            cash.done()
        if tracker.seen:
            tell("tokens usd" if priced else "tokens")
    if tracker.seen and not priced and max_usd is not None:
        why = "it reported a token total that is not split into input and output, and these have different prices. A price in router.json does not change that" if tracker.unsplit else \
            f"no price for what it used ({', '.join(sorted(tracker.models)) or model or 'model not named'}); add the model to usd_per_1m in router.json before the limit is raised"
        print(f"note: the cost of this run is unknown: {why}.", file=sys.stderr)
    if gave_up.is_set():
        print("note: the worker exited, but a process it started still holds its output and could not be found; it may still be running", file=sys.stderr)
    elif stopped:  # after the usage is safe
        print("note: the worker exited but left a process running; it was stopped (TASKRAIL_KEEP_BACKGROUND=1 keeps it)", file=sys.stderr)
    if late_stop and not return_code:
        print("STOPPED: task dollar budget exceeded" + ENDED, file=sys.stderr)
        return 3
    if tracker.waiting and not return_code:
        print("error: the agent ended its turn to wait for something it had started, so its work may be unfinished", file=sys.stderr)
        return 4
    return return_code


if __name__ == "__main__":
    sys.exit(main())
