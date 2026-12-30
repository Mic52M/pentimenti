# Reference

[Options](#options) · [Configuration](#configuration) · [Watch your own functions](#watch-your-own-functions) · [Changes not to count](#changes-not-to-count) · [Faster on the second run](#faster-on-the-second-run) · [PostgreSQL and parallel tests](#postgresql-and-parallel-tests) · [The JSON result](#the-json-result) · [Exit codes](#exit-codes)

## Options

```bash
pentimenti [BASE] [HEAD] [options] [-- COMMAND]
```

BASE is the old version (default: the last commit), HEAD the new one (default: your working files, uncommitted changes included). COMMAND runs your tests (default: `python manage.py test` for a Django project without pytest, otherwise `python -m pytest`), with the Python of the project's environment: the one pentimenti is installed in when it is active, otherwise `.venv`, `venv` or `env` from the app's folder up to the top of the repository, the one of Poetry or Pipenv, or the active one.

| Option | |
|---|---|
| `-s FILE` | Run this test file on both versions, even if it is new |
| `--tests base\|head` | Whose tests to run. Default: the old ones, so that the new code meets the old expectations and an edited test cannot hide a change. The report names the test files the change edits, which therefore did not run. With `head`, new test functions that pass on the old version too are listed: they do not test the change. Under pytest, a new test file that does not import on the old version is listed with the reason, and the other tests are still compared |
| `--all-tests` | Run every test. By default only the tests that reach the functions the change edits run (see [below](#faster-on-the-second-run)) |
| `--confirm` | When something changed, run the new version once more and count only the changes that show again; a note names the others. For apps where threads or concurrent tasks finish in an order of their own. The extra run happens only when there is a change. Without this option it happens for what can vary by itself, and then only that has to show again: something, other than a read, that the old version already does more or fewer times by chance, and a size (`199 bytes`) that moves by 3 bytes or less, as when a time inside it has a digit less |
| `--no-cache` | Run the old version again even if its results were kept from an earlier run |
| `--keep-recordings FOLDER` | Save what the runs recorded in a new folder, which only you can read: it holds what your tests send and receive |
| `--copy .env` | Copy a file or folder that git ignores and the app needs. When no test can start, the message names the ones left out |
| `--cwd backend` | The app is in a subfolder |
| `--json FILE` | Also write the whole result for other tools (see [below](#the-json-result)) |
| `--markdown` | Print Markdown, for pull request comments |
| `--limit N` | Changes shown per section (default 12); `--json` always holds them all |
| `--timeout SECONDS` | Time allowed for each of the three runs |
| `--watch MODULE:FUNCTION` | Also record the calls to this function (see [below](#watch-your-own-functions)); repeatable |
| `--fresh-db URL` | A PostgreSQL database to empty before each run (see [below](#postgresql-and-parallel-tests)); repeatable |
| `--no-config` | Leave out the options in `pyproject.toml` |
| `--init` | Set the project up: list its tests to see that they can run, write the workflow that comments on pull requests and, for a Django project that needs it, `DJANGO_SETTINGS_MODULE` in `pyproject.toml`. It writes nothing when the tests cannot be listed, and replaces no file |
| `--demo` | Show what pentimenti does, on a small app made for it |
| `--verbose` | Show the output of the tests |
| `--fail-on-risk` | Exit with 1 when the report lists a [risk](../README.md#risks) |
| `--fail-on-change` | Exit with 1 when behaviour changed (a change in database reads alone does not count). Unmet expectations always exit with 1, and a run that compared nothing (every scenario fails on base) exits with 2 |

## Configuration

What a project always needs can stay in its `pyproject.toml`, so that everyone, the GitHub Action and coding agents run the same check with plain `pentimenti`:

```toml
[tool.pentimenti]
command = ".venv/bin/python -m pytest -q tests/api"
base = "main"
copy = [".env"]
env = { DJANGO_SETTINGS_MODULE = "tests.settings" }
fail-on = "risk"
watch = ["billing.gateway:Gateway.charge"]
ignore = [{ where = "GET /health: uptime", why = "counts seconds since the start" }]
```

| Key | |
|---|---|
| `command` | The test command, as a text or a list |
| `base`, `tests`, `cwd`, `limit`, `timeout` | As the options of the same name |
| `copy`, `fresh-db`, `watch` | Lists, added to what the command line gives |
| `env` | Environment variables the tests need, as texts. One that is set already wins. Not a place for secrets: the file is in the repository |
| `confirm`, `all-tests` | `true` to turn them on |
| `fail-on` | `"risk"`, `"change"`, or a list of both |
| `ignore` | Changes not to count (see [below](#changes-not-to-count)) |

Paths start from the folder of the file, and so does the app when there is no `cwd`. pentimenti takes the nearest `pyproject.toml` that has the table, from the current folder (or that of `--cwd`) up to the top of the repository. What you type wins over what the file says. A key it does not know stops it, with the list of those it does. When the change under review edits the table, a note says which keys.

## Watch your own functions

pentimenti records what the app does through the libraries in [the table](../README.md#what-it-records). For the rest (a client of your own, a driver it does not know, a calculation with no outside effect) name a function, and each call is recorded with its arguments by name:

```bash
pentimenti --watch billing.gateway:Gateway.charge --watch pricing:discount
```

```text
WATCHED CALLS
 * Gateway.charge: amount  [1 scenario, e.g. test_checkout]
     was: 100
     now: 120
```

It takes `module:function` or `module:Class.method`; `module:Class` watches what the class is created with. `pentimenti.expect("change", where="Gateway.charge: amount")` works on it as on any effect. The function itself runs as always. The arguments are recorded, not the result; those whose names hold `token`, `secret`, `key`, `password` and the like as fingerprints.

What cannot be watched is named with the reason: a module that no test imports, a name that is not there, or an object that is more than a function, such as a Celery task or one wrapped in `functools.lru_cache`. An alias made with `from billing.gateway import charge` is watched too, unless the two modules import each other.

## Changes not to count

`pentimenti HEAD HEAD` shows what an app changes by itself. pentimenti learns most of it from its two runs of the old version; for the rest there are the `ignore` rules. Each needs `where`, a piece of a title in the report as in `expect`, and `why`:

```toml
ignore = [{ where = "GET /health: uptime", why = "counts seconds since the start" }]
```

The report always says what each rule set aside, with its reason. A rule cannot hide a test that now fails, a [risk](../README.md#risks), or itself: **the rules used are those of the old version**, so a change that adds one does not benefit from it, and the report says that it edits them. An effect that a rule ignores can still meet an `expect("change")`, and does not break an `expect("same")`.

## Faster on the second run

The old version's results are kept in `~/.cache/pentimenti` (or `$PENTIMENTI_CACHE`), so while you iterate on a change against the same base, only the new version runs. They are reused only with the same base commit, command, tests, scenario files, pentimenti version, environment variables, installed packages and day; the report says when they were.

The first run also learns which functions of the project each test starts (Python 3.12 or newer). From then on, when a change edits functions, only the tests that start one of them run, on both versions. A function added, removed or renamed counts as the tests that started that name, or any function of the same name it may now override. Every test runs when the change can reach any of them: other code that runs on import (module or class level statements, decorators other than `staticmethod`, `classmethod`, `property` and caches, special methods such as `__eq__`, a new module), a function that also runs outside a single test (a shared fixture, `setUpClass`, a migration), or a file other than Python code and documentation, such as a template. With `--tests base`, the change's own test files do not count, since they do not run. The report says which tests ran, or why all of them did.

Measured on commits already checked by hand, with the same report as the full run each time: on Mealie, a fix ran 21 of 3,983 tests in 3 minutes instead of 7, and 12 seconds on the second run; on Healthchecks, 7 of 1,796 tests, 2 seconds on the second run.

## PostgreSQL and parallel tests

Django's test runner makes a new test database for each run. Other apps often point their tests at one database: give it with `--fresh-db postgresql://user:password@localhost/app_pentimenti`, and pentimenti empties it before each of the three runs. It creates that database itself, and refuses to empty one it did not create.

PostgreSQL does two things on its own that would show up as changes:

- **Ids.** A sequence does not go back when a test rolls back, so the ids a test gets depend on every test before it. pentimenti starts every sequence, in each scenario, at a value that depends only on the scenario's name.
- **Row order.** A query without `ORDER BY` returns rows in the order they lie on disk, and autovacuum rearranges them, and changes query plans, at moments of its own. Run the server with autovacuum off while comparing, for example `docker run -e POSTGRES_PASSWORD=... -p 5432:5432 postgres:17 -c autovacuum=off`. The report warns when it is on.

On Mealie, `pentimenti HEAD HEAD` on PostgreSQL went from 22,597 changes with autovacuum on to 3 with it off, out of 334,000 effects. On Healthchecks it is 0, and two commits give the same report as on SQLite.

`pytest -n` (pytest-xdist) and `manage.py test --parallel` work. Under pytest-xdist, pentimenti puts each test file on the same worker, in the same order, in every run, so that what a test finds left by earlier tests does not change from run to run. On Mealie, `-n 4` halves the time (203 seconds instead of 423) with no noise, and a commit gives the same changes as a serial run.

## The JSON result

`--json FILE` writes everything the report is made of, for a dashboard, a bot or a check of your own. `schema` is 1; it goes up when a field in this table is removed or changes meaning. New fields can appear without it.

| Field | |
|---|---|
| `schema`, `pentimenti` | Version of this format, and of the tool |
| `base`, `head` | The two versions: short commit ids, or `working files` |
| `scenarios`, `effects`, `changed` | How many scenarios and effects were compared, and how many scenarios have a change |
| `edits` | The changes. Each has `kind` (`response`, `sql`, `email`, `http`, `call`, ...), `title`, `before`, `after`, `count`, `read` (a database read, with no outside effect), `scenarios` and `shown_in`, the scenario `before` and `after` come from |
| `risks` | Each with `what` and the number of `scenarios` |
| `expectations` | Each with `scenario`, `what`, `where`, `ok` and `detail` |
| `broken`, `fixed`, `missing` | Scenarios that now fail, each with the reason; that now pass; that did not run on the new version |
| `unseen` | Changed lines: `total`, and `files` with those that never ran. `where` says for each group of them what a scenario must do to get there: `file`, `lines`, `function`, `when` (the conditions on the way, outermost first) and `tests` (those that start the function already; `null` when not known). `unavailable` says why it is not known |
| `ignored` | What each `ignore` rule set aside: `where`, `why`, `titles`, `scenarios` |
| `warnings` | The notes at the end of the report |

Other fields are details of the report and can change. For example, every change that is not a database read:

```bash
pentimenti main --json out.json
jq -r '.edits[] | select(.read | not) | .title' out.json
```

## Exit codes

| | |
|---|---|
| 0 | Nothing to fail on. There may be changes: read the report |
| 1 | An expectation is not met, or, when asked with `--fail-on-risk` or `--fail-on-change`, there is a risk or a change |
| 2 | pentimenti could not run, or nothing could be compared |
