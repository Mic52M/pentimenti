# pentimenti

`git diff` shows the lines that changed; `pentimenti` shows what the app now does differently. An open-source tool for Python, made for people who review code written by agents.

Everything in this repository is written in English: code, README, docs, commit messages and command output.

Read `docs/CONTEXT.md` before proposing new directions or features: it says what was already ruled out and why. `docs/ROADMAP.md` lists the next steps in order. `docs/ITERATIONS.md` describes how work is done now: rounds of use, fix and measurement, with a log.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # on macOS inside iCloud: venv in ~/.venvs/pentimenti, .venv is a link
.venv/bin/python -m pytest -q          # 530 tests; add -n 4 to run them in parallel (PostgreSQL and MySQL tests run with PENTIMENTI_TEST_PG and PENTIMENTI_TEST_MYSQL)
.venv/bin/pentimenti HEAD HEAD            # noise check: must say "No change observed"
.venv/bin/python tools/small_changes.py   # 43 small changes, one app each: exits with 1 if one outside the known limits goes unreported
.venv/bin/python tools/missed_changes.py CLONE OUT.jsonl --path PACKAGE -- TEST COMMAND   # random edits in a real app, in a clone made for it
.venv/bin/pentimenti HEAD HEAD --all-tests --keep-recordings DIR && .venv/bin/python tools/altered_recordings.py DIR   # thousands of altered effects: does the comparison see each?
```

## How it works

1. `cli.py` prepares one version at a time in a temporary git worktree, always at the same path, and runs the tests three times: base, base again with another seed, head. Head runs once more with `--confirm`, or when what changed can vary by itself. `init.py` is `--init`.
2. `_inject/` goes on the observed project's PYTHONPATH. `sitecustomize.py` starts `pentimenti_recorder.py`, which hooks libraries as they are imported and writes one JSONL file per process. `pentimenti_pytest.py` marks where scenarios start and end under pytest; under unittest the recorder does it.
3. `normalize.py` masks values that are random by construction (uuids, tokens, dates).
4. `compare.py` learns what varies by itself by comparing the two base runs, then compares the first with head and groups equal changes.
5. `report.py` prints text or Markdown. Database reads always go last.
6. `select.py` finds the functions whose body changes and, from the test → function map recorded on base, the tests to run; it gives up (all tests) for anything that runs at import or outside a single test. `cache.py` keeps the map and the base runs in `~/.cache/pentimenti`: the worktree has a fixed path per repository, with a lock, because paths end up in the data. `gaps.py` says how a scenario reaches changed lines that never ran.
7. `freshdb.py` empties a PostgreSQL database that pentimenti created, before each run (`--fresh-db`).
8. `config.py` reads `[tool.pentimenti]`. The `ignore` rules used are those of the old version, so that a change cannot hide itself. `demo.py` holds the app of `--demo`.

## Rules

- The recorder runs inside other people's processes: standard library only (plus `time_machine`, optional), and no probe may raise or change the app's behaviour.
- After any change to the recorder, normalization or comparison, measure noise again on a real app with `pentimenti HEAD HEAD`, and what is missed with `tools/altered_recordings.py`. A false change is a serious defect; so is a missed one, and a rule that removes the first can make the second.
- A normalization rule must be general, never tailored to one app. If it can hide real changes, say so in `docs/LIMITS.md`.
- `README.md` is the front page and stays short: options, configuration and the JSON format go in `docs/REFERENCE.md`, measures in `docs/ACCURACY.md`, limits in `docs/LIMITS.md`. `tests/test_docs.py` checks that the reference names every option, key and field.
- Only what was tried goes into the README and those pages. Every probe it claims has a case in `tests/test_probes.py`.
- The report states observed facts. No model judgement inside the tool.
- Never write "no side effects": at most "no other change observed in N scenarios".
