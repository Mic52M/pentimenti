# Changelog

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
