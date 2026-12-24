# Contributing

Thanks for looking. TaskRail is small on purpose: Python standard library only, no daemon, no hidden background work.

## Set up and test
```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .
python -m pip install pyflakes
python scripts/lint.py                               # pyflakes over the code
python -m unittest discover -s tests                 # about 5 minutes; a few slow tests spawn real processes
python scripts/release_check.py                      # builds, installs into fresh venvs, checks the installed product
bash scripts/verify-taskrail.sh                      # about a minute: every main guarantee through the installed programs (install TaskRail first: pip install .)
python scripts/mcp_conformance.py                    # independent MCP client probe
python scripts/portability_probe.py                  # concurrency, kill/recovery, timeouts, paths
```
CI runs the suite on Linux, Windows and macOS (Python 3.10 and 3.12) plus the release check.

Run the suite once from a plain checkout **without** installing the package (CI does); an editable install can hide a missing `PYTHONPATH` in subprocess tests. Release steps are in [docs/RELEASING.md](docs/RELEASING.md).

## Ground rules
- **No third-party runtime dependencies.** A feature that needs one belongs in an optional adapter.
- **Keep runtime-specific code in thin adapters.** The core must work with no particular agent, model provider or wrapper installed. OpenClaw, Claude Code and Codex are optional.
- **Never fabricate numbers.** Every figure carries a quality label (`observed`, `calculated`, `reported`, `estimated`, `unavailable`). Missing data is shown as missing.
- **Tests with real behaviour.** Prefer real processes and real files over mocks (see `tests/test_recovery.py`). A bug fix comes with a test that fails without it.
- **Report negative results.** Experiments are preregistered and frozen before running; failures stay in the data. See `docs/research/`.
- No secrets, personal paths, machine names or private data in commits, tests, fixtures or examples.
- Windows and Linux both matter: do not use `subprocess.run(timeout=...)` for anything that can spawn children; use `taskrail.shell.run_tree`.

## Pull requests
Small, focused, with tests and a CHANGELOG line. Describe what you verified and on which platform.
