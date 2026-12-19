#!/usr/bin/env python3
"""Wrap Codex or Claude CLI workers so TaskRail can record token usage.

Usage:
    taskrail-usage-wrap --format codex|claude -- <worker command...>

The wrapper runs the worker command without a shell, streams the worker's stdout to our
stdout line by line, leaves stderr connected to our stderr, and watches stdout for usage
metadata. If TASKRAIL_USAGE_FILE is set, the wrapper writes a JSON object like:

    {"tokens": N, "input": I, "cached": C, "output": O, "source": "codex|claude"}

Budget handling is best-effort for CLI workers: unlike taskrail-router, this wrapper
cannot stop a model call before it starts. If TASKRAIL_MAX_TOKENS is set and observed usage
crosses that limit while streaming, the wrapper terminates the child process, writes usage,
prints "STOPPED: task token budget exceeded" to stderr, and exits 3.

How soon usage is visible depends on the CLI:
- claude (`-p --output-format stream-json --verbose`): every assistant event carries that API
  call's usage, so the wrapper can stop mid-run; overshoot is at most one API call. With
  `--output-format json` usage only arrives at the end.
- codex (`exec --json`): usage arrives in `turn.completed` at the end of the run, so a single
  run cannot be stopped early; the usage is still recorded and TaskRail refuses the next run
  once the task budget is spent.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


class UsageTracker:
    def __init__(self, source: str) -> None:
        self.source = source
        self.seen = False
        self.input_tokens = 0
        self.cached_tokens = 0
        self.output_tokens = 0
        self._event_index = -1
        self._codex_turn_input = 0
        self._codex_turn_cached = 0
        self._codex_turn_output = 0
        self._claude_calls: dict[str, tuple[int, int, int]] = {}  # message id -> (input, cached, output)

    def total(self) -> int:
        return self.input_tokens + self.cached_tokens + self.output_tokens

    def payload(self) -> dict[str, Any]:
        return {
            "tokens": self.total(),
            "input": self.input_tokens,
            "cached": self.cached_tokens,
            "output": self.output_tokens,
            "source": self.source,
        }

    def _update_if_newer(self, event_index: int, *, input_tokens: int, cached_tokens: int, output_tokens: int) -> None:
        if event_index < self._event_index:
            return
        self._event_index = event_index
        self.seen = True
        self.input_tokens = input_tokens
        self.cached_tokens = cached_tokens
        self.output_tokens = output_tokens

    def ingest(self, raw_line: str, event_index: int) -> None:
        line = raw_line.strip()
        if not line:
            return
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return
        if self.source == "codex":
            self._ingest_codex(event, event_index)
        else:
            self._ingest_claude(event, event_index)

    def _ingest_codex(self, event: dict[str, Any], event_index: int) -> None:
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
            self._codex_turn_input += _as_int(usage.get("input_tokens"))
            self._codex_turn_cached += _as_int(usage.get("cached_input_tokens"))
            self._codex_turn_output += _as_int(usage.get("output_tokens"))
            self._update_if_newer(
                event_index,
                input_tokens=self._codex_turn_input,
                cached_tokens=self._codex_turn_cached,
                output_tokens=self._codex_turn_output,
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
        if not isinstance(total_usage, dict):
            return
        self._update_if_newer(
            event_index,
            input_tokens=_as_int(total_usage.get("input_tokens")),
            cached_tokens=_as_int(total_usage.get("cached_input_tokens")),
            output_tokens=_as_int(total_usage.get("output_tokens")),
        )

    def _ingest_claude(self, event: dict[str, Any], event_index: int) -> None:
        message = event.get("message")
        if event.get("type") == "assistant" and isinstance(message, dict) and isinstance(message.get("usage"), dict):
            # stream-json: one event per content block; blocks of one API call share message.id
            u = message["usage"]
            self._claude_calls[str(message.get("id"))] = (
                _as_int(u.get("input_tokens")) + _as_int(u.get("cache_creation_input_tokens")),
                _as_int(u.get("cache_read_input_tokens")),
                _as_int(u.get("output_tokens")),
            )
            calls = self._claude_calls.values()
            self._update_if_newer(
                event_index,
                input_tokens=sum(c[0] for c in calls),
                cached_tokens=sum(c[1] for c in calls),
                output_tokens=sum(c[2] for c in calls),
            )
            return
        if event.get("type") != "result" or not isinstance(event.get("usage"), dict):
            return
        usage = event["usage"]
        input_tokens = _as_int(usage.get("input_tokens")) + _as_int(usage.get("cache_creation_input_tokens"))
        cached_tokens = _as_int(usage.get("cache_read_input_tokens"))
        output_tokens = _as_int(usage.get("output_tokens"))
        self._update_if_newer(
            event_index,
            input_tokens=input_tokens,
            cached_tokens=cached_tokens,
            output_tokens=output_tokens,
        )


def write_usage_file(tracker: UsageTracker) -> None:
    usage_path = os.environ.get("TASKRAIL_USAGE_FILE")
    if not usage_path:
        return
    with open(usage_path, "w", encoding="utf-8") as handle:
        json.dump(tracker.payload(), handle)


def stop_child(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--format", choices=["codex", "claude"], required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command and args.command[0] == "--":
        args.command = args.command[1:]
    if not args.command:
        parser.error("missing worker command after --")
    return args


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv or sys.argv[1:])
    tracker = UsageTracker(args.format)
    max_tokens_env = os.environ.get("TASKRAIL_MAX_TOKENS")
    max_tokens = int(max_tokens_env) if max_tokens_env else None

    command = list(args.command)
    resolved = shutil.which(command[0])  # Windows: codex/claude are .cmd shims Popen won't find without a shell
    if resolved:
        command[0] = resolved
    proc = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=None,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    assert proc.stdout is not None
    budget_exceeded = False
    event_index = 0
    try:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            tracker.ingest(line, event_index)
            if tracker.seen:
                write_usage_file(tracker)
                if max_tokens is not None and tracker.total() > max_tokens:
                    budget_exceeded = True
                    break
            event_index += 1
    finally:
        proc.stdout.close()

    if budget_exceeded:
        stop_child(proc)
        write_usage_file(tracker)
        print("STOPPED: task token budget exceeded", file=sys.stderr)
        return 3

    return_code = proc.wait()
    write_usage_file(tracker)
    return return_code


if __name__ == "__main__":
    sys.exit(main())
