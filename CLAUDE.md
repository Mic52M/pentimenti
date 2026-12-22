# pentimenti

`git diff` shows the lines that changed; `pentimenti` shows what the app now does differently. An open-source tool for Python, made for people who review code written by agents.

Everything in this repository is written in English: code, README, docs, commit messages and command output.

Read `docs/CONTEXT.md` before proposing new directions or features: it says what was already ruled out and why. `docs/ROADMAP.md` lists the next steps in order. `docs/ITERATIONS.md` describes how work is done now: rounds of use, fix and measurement, with a log.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # on macOS inside iCloud: venv in ~/.venvs/pentimenti, .venv is a link
.venv/bin/python -m pytest -q          # 260 tests; add -n 4 to run them in parallel (PostgreSQL tests run with PENTIMENTI_TEST_PG)
.venv/bin/pentimenti HEAD HEAD            # noise check: must say "No change observed"
```

## How it works

1. `cli.py` prepares one version at a time in a temporary git worktree, always at the same path, and runs the tests three times: base, base again with another seed, head.
2. `_inject/` goes on the observed project's PYTHONPATH. `sitecustomize.py` starts `pentimenti_recorder.py`, which hooks libraries as they are imported and writes one JSONL file per process. `pentimenti_pytest.py` marks where scenarios start and end under pytest; under unittest the recorder does it.
3. `normalize.py` masks values that are random by construction (uuids, tokens, dates).
4. `compare.py` learns what varies by itself by comparing the two base runs, then compares the first with head and groups equal changes.
5. `report.py` prints text or Markdown. Database reads always go last.
6. `select.py` finds the functions whose body changes and, from the test → function map recorded on base, the tests to run; it gives up (all tests) for anything that runs at import or outside a single test. `cache.py` keeps the map and the base runs in `~/.cache/pentimenti`: the worktree has a fixed path per repository, with a lock, because paths end up in the data.
7. `freshdb.py` empties a PostgreSQL database that pentimenti created, before each run (`--fresh-db`).

## Rules

- The recorder runs inside other people's processes: standard library only (plus `time_machine`, optional), and no probe may raise or change the app's behaviour.
- After any change to the recorder, normalization or comparison, measure noise again on a real app with `pentimenti HEAD HEAD`. A false change is a serious defect.
- A normalization rule must be general, never tailored to one app. If it can hide real changes, say so in the README's limits.
- Only what was tried goes into the README. Every probe it claims has a case in `tests/test_probes.py`.
- The report states observed facts. No model judgement inside the tool.
- Never write "no side effects": at most "no other change observed in N scenarios".
