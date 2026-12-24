# Changelog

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
