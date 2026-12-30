# Changelog

## Not released

### Added

- "Not observed" says what a scenario must do to reach the changed lines that no test ran: the function, the conditions on the way there, and a test that starts that function already. The same is in the JSON, under `unseen.where`.

### Changed

- An error that the app writes in its log, and did not write before, is a risk: it is in the verdict line, and `--fail-on-risk` counts it. Before, a report could say "no risk found" above an error that the app had caught.
- The skill for coding agents starts from the project's tests, then writes scenarios for the lines they do not reach, and goes on until the lines that matter ran.

## 0.4.0 (December 30, 2026)

### Added

- It works from outside the project: `uvx pentimenti`, pipx or a global install find the environment the tests run in (`.venv`, `venv`, `env`, Poetry's, Pipenv's or the active one), say which one they use, and pin the clock there without installing anything.
- `pentimenti --init` lists the project's tests to see that they can run, and writes the GitHub workflow with the steps that install the project. For a Django project that needs it, also the settings module in `pyproject.toml`.
- Logs written with `loguru` and `structlog` are recorded.
- `env` in `[tool.pentimenti]`: the variables the tests need.
- Python 3.15.

### Changed

- A note says when a test that fails on both versions had just asked the database for the time, whose clock is not pinned.
- The GitHub Action does not touch the project's environment when there is one in the checkout (uv, Poetry, Pipenv): pentimenti goes in another, made with the same Python.
- When what changed is something that the old version already does more or fewer times by itself, such as a write left to a queue, or a size that moves by a byte or two, head runs once more without asking, and that change counts only if it shows again. `--confirm` still does it for every change.
- When no test can start, the message says what is missing: the packages, the Django settings and which ones the project's files mention, or the folder of the app.
- With `--cwd`, the options are read from the `pyproject.toml` of that folder, when it has the table.

### Fixed

- Tests that make a folder with a random name directly in `/tmp` failed on head: the names are the same in each run, and the first run had left its own. What a run makes there is now removed when it ends.
- With two copies of pentimenti on the path, as when the tests of a project run pentimenti themselves, each started the other again and again: every program took seven seconds more to start, and could be recorded wrongly.
- Reported as changes though nothing had changed:
  - what a queue or a thread writes a few tests later, several tests in a row;
  - log lines that a background task writes at moments of its own, and the content of the files a logger writes;
  - an SQL function or a copied table whose name holds random digits, a random word that holds `0x`;
  - a few milliseconds in JSON printed on more lines or said in words (`3 rows in 0.01s`), and the order of the keys in a file of JSON;
  - how many times a mock in place of `time.monotonic` or another clock of `time` is read;
  - the reads of a test that asks a table again and again until another program is done.

## 0.3.1 (December 29, 2026)

### Fixed

- A base run in which every test failed, because the database was down or a setting was wrong, was kept and compared with head on the next run. It is no longer kept, and no longer used to choose which tests to run.
- On SQLite, Django's `TransactionTestCase` leaves the counters of automatic ids where they are, so a test that ran on one version only moved the ids of every later test, and each was reported. An id that moved by no more than the rows inserted before it is not a change, as on MySQL.
- Reported as changes though nothing had changed: a time padded to a width in a log (`{ms:6.2f}ms`), a time that stops at the hour (`2026-12-29T10`) or has its milliseconds in a tag of their own, a tiny measure (`9.1e-06`), a measured duration in JSON kept as text, up to 10 ms, and, in JSON, a name that is the digest of something that varies.
- The columns of `INSERT OR IGNORE`, `INSERT IGNORE` and `REPLACE` had no names in the report.
- A scenario with `import pentimenti` did not load when pentimenti was installed outside the project's environment.

### Changed

- When every scenario fails on base, the report gives the reason of the first one.
- New example, `examples/regressions`: four commits of open source projects that caused a problem.

## 0.3.0 (December 29, 2026)

### Added

- `[tool.pentimenti]` in `pyproject.toml`: the test command, the base and the other options a project always needs, for everyone, the GitHub Action and coding agents.
- `ignore` rules there, for changes a project does not want counted. Each needs a reason, and the report always says what it set aside. The rules used are those of the old version, so a change cannot hide itself; none hides a failure or a risk.
- `--watch module:function` records the calls to a function of yours, with its arguments by name: a client pentimenti does not know, or a calculation with no outside effect.
- `pentimenti --demo` shows what it does in a few seconds, with nothing else to install.
- The JSON result has a version (`schema`) and is documented, with the rest of the options, in `docs/REFERENCE.md`.

### Fixed

- An email, a call or a mock added before others of the same kind was reported as a change to each of them, and the last one as new. The effects paired are now those most alike.

### Changed

- The README is shorter: options, measures and limits have pages of their own in `docs/`.

## 0.2.1 (December 24, 2026)

**Upgrade if your code gives the query by name: with 0.2.0 `execute(query=...)` failed under pentimenti.**

### Fixed

- `execute(query=...)` with psycopg and psycopg2, and `fetch(query=...)` with asyncpg, raised a `TypeError` that the app alone does not. Every function pentimenti stands in for now takes its arguments by the original's names, and a test checks them all.
- Emails sent with `sendmail(from_addr=..., to_addrs=...)` and commands run with Typer's `invoke(app=...)` were not recorded.
- psycopg2's `DictCursor`, `RealDictCursor` and `NamedTupleCursor` were not recorded.
- Under pytest-xdist, `--dist=loadgroup` was ignored: tests of one group ran in several workers at once.
- What one run left in the temporary folder was there for the next. Each run has its own.
- False changes: the order of calls made by several threads and of the same lines of a log, loops against the clock, dates of files, measures told to StatsD, a local server that hangs up under one error or another.

### Added

- PyMySQL, mysqlclient, MySQL Connector/Python and aiomysql without an ORM. MariaDB and MySQL are tested, and automatic ids that shift there, where a rollback does not take them back, are told from a change.

## 0.2.0 (December 24, 2026)

**Upgrade if you use 0.1.0: it could change what your tests do.**

### Fixed

- Rows given to `executemany` as a generator were read by pentimenti before the database driver, so nothing was written. Affected sqlite3, Django, psycopg, psycopg2 and asyncpg.
- What is recorded, and the temporary copy of the project (with the files given to `--copy`, such as `.env`), could be read by other users of the same machine. Now only by yours.
- A streamed response that never ends blocked the test that opened it.
- `tempfile` could run out of names after several runs on recent Pythons.
- Python warnings were attributed to pentimenti instead of the app.
- Changes that went unreported: dates moved by less than their mask, values that look random but are fixed in the code, `n + 1` becoming `n - 1` in SQL, rows added to an `executemany`, pages holding a random part, the cost of a password hash, answers of servers on the same machine.
- Values that went uncompared: all those of a scenario where any statement ran once more by chance; those of rows written in another order in the second run; every item of a list when one of them varied; the number of rows and reads in tests that create a random number of them.
- False changes on apps never tried before: numbered SQL parameters, background threads, caches that last a second, measured durations, attempts at files and folders that do nothing.
- Memory and time on large suites: datasette went from 2 GB of recordings per run to 0.2 GB.

### Added

- Records sessions, what files hold and their permissions, all response headers but those that vary by themselves, logs of the app's own code, sockets, Celery tasks, Redis writes, AWS calls, urllib3, and Click and Typer commands.
- `--confirm` runs the new version once more when something changed, and counts only the changes that show again.
- The tests that fail on both versions are named, and so are the ignored files a run may be missing.
- The errors of a first run (no git repository, no commits, no pytest, no tests) say what to do.
- `--keep-recordings` saves what the runs recorded.
- `tools/missed_changes.py`, `tools/small_changes.py` and `tools/altered_recordings.py` measure what goes unreported.

## 0.1.0 (December 19, 2026)

First release.
