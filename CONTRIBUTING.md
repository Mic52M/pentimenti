# Contributing

The most useful thing you can send is a case: an app on which pentimenti reports a change that did not happen, or stays silent about one that did. There is an [issue form](https://github.com/Mic52M/pentimenti/issues/new/choose) for each.

## Set up

```bash
git clone https://github.com/Mic52M/pentimenti && cd pentimenti
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q -n 4
```

`pycurl` and `psycopg2` may need the headers of libcurl and PostgreSQL if there is no ready-made package for your system. The PostgreSQL and MySQL tests are skipped unless you point them to a server, where the first may create databases:

```bash
docker run -d -e POSTGRES_PASSWORD=pw -p 5432:5432 postgres:17
docker run -d -e MYSQL_ROOT_PASSWORD=pw -e MYSQL_DATABASE=test -p 3306:3306 mysql:8.4
PENTIMENTI_TEST_PG=postgresql://postgres:pw@localhost:5432 PENTIMENTI_TEST_MYSQL=mysql://root:pw@127.0.0.1/test \
    .venv/bin/python -m pytest -q
```

## Where things are

| | |
|---|---|
| `src/pentimenti/cli.py` | Checks out each version, runs the tests three times |
| `src/pentimenti/_inject/` | Runs inside the observed project: records what it does |
| `src/pentimenti/normalize.py` | Masks what is random by construction: uuids, tokens, dates |
| `src/pentimenti/compare.py` | Learns what varies by itself, then finds and groups the changes |
| `src/pentimenti/report.py` | Prints the report |
| `src/pentimenti/config.py` | The options in `[tool.pentimenti]` |
| `src/pentimenti/demo.py` | The small app of `--demo` |
| `src/pentimenti/select.py`, `cache.py` | Choose the tests to run, keep the old version's results |

`CLAUDE.md` explains how they fit together, and `docs/ITERATIONS.md` logs every defect found so far, with its cause.

## Rules

- **The recorder must not change the app.** It uses the standard library only (plus `time_machine`, optional), and no probe may raise, consume an iterator, or alter a result. `tests/test_harmless.py` runs programs with and without it and compares their output.
- **A false change is a serious defect.** After touching the recorder, normalization or comparison, run `pentimenti HEAD HEAD --all-tests` on a real app: it must say "No change observed".
- **So is a missed one.** `tools/small_changes.py` makes 43 small changes a reviewer would want to see. `tools/altered_recordings.py` alters real recordings, thousands of effects in minutes. `tools/missed_changes.py` makes random edits in a real app, in a clone made for it, and lists those that go unreported.
- **Rules are general.** A normalization rule is never tailored to one app. If it can hide a real change, [docs/LIMITS.md](docs/LIMITS.md) says so.
- **Facts only.** The report says what was observed. No model judges anything inside the tool.
- Every probe the README claims has a case in `tests/test_probes.py`, and every fix has a test that fails without it.

By contributing you agree that your work is released under the [Apache-2.0 license](LICENSE).
