# pentimenti

**`git diff` shows which lines changed. `pentimenti` shows what your app does differently.**

It runs the old and the new version of your code on the same scenarios, records what each one does to the outside world, and prints the difference: API responses, database writes, emails, outgoing calls, files.

![An agent's commit claims three things; pentimenti runs both versions and finds that two are false](https://raw.githubusercontent.com/Mic52M/pentimenti/main/docs/demo.gif)

```console
$ pentimenti main my-branch -s tests/scenario_delete_user.py

2 changes in behaviour, seen in 1 of 1 scenario; 2 more in database reads.
Verdict: no risk found, 1 changed line never executed.

RESPONSES
 * GET /api/recipes/orphan-pie: status
     was: 500 {"detail": {"message": "Unknown Error", "error": true, "exception": "ValidationError"}}
     now: 200 {"id": "<uuid>", "userId": "<uuid>", "householdId": "<uuid>", "groupId": "<uuid>", "name": "Orphan pie", …

DATABASE WRITES
 * UPDATE recipes now also runs
     now: user_id='<hex>', update_at='<time>' where user_id='<hex>', group_id='<hex>'

DATABASE READS
 * SELECT recipes now also runs
 * SELECT users now also runs

NOT OBSERVED
1 of 8 changed lines was never executed, so nothing above covers them:
 * mealie/repos/repository_users.py: 89
```

That is real output, shortened, from [a commit of Mealie](https://github.com/mealie-recipes/mealie/commit/9e5af2b70).

## Why

Coding agents write changes faster than anyone can read them, and describe them with confidence. Tests check only what their author thought of. A summary written by a model is an opinion. pentimenti runs the code and reports what it saw, and checks it against what the change claims.

It puts first what a reviewer must not miss: a route now answered without credentials, a weakened cookie or security header, a call to a new outside host, an email to a new recipient. It names the new tests that would have passed without the change. And it tells you what it did **not** see: the changed lines that no scenario executed.

### Check what the change claims

An agent's commit says: *"Requests to /orders and the /live WebSocket without the token are now refused with 401. Nothing else changes."* Declare each sentence on a scenario, and pentimenti checks it against what both versions actually did:

```python
import pentimenti

@pentimenti.expect("change", where="POST /orders: status")
def test_order_without_token_is_refused(): ...

@pentimenti.expect("change", where="WS /live: status")
def test_live_feed_without_token_is_refused(): ...

@pentimenti.expect("same")
def test_bulk_order_with_token_is_unchanged(): ...
```

```console
6 changes in behaviour, seen in 3 of 3 scenarios; 2 more in database reads.
Verdict: 2 of 3 claims not met, no risk found, every changed line executed.
Scenario names below start with test_claims.py::

EXPECTATIONS
2 of 3 expectations not met.
 * FAIL test_bulk_order_with_token_is_unchanged (expected same)
     expected no change, but: POST /orders: id, POST /orders: total, INSERT orders: total has a new
     value
     note: an earlier scenario changed what it writes (test_order_without_token_is_refused,
     test_live_feed_without_token_is_refused): if they share data, as with fixtures kept across
     tests, the change may come from there
 * FAIL test_live_feed_without_token_is_refused (expected change in 'WS /live: status')
     expected a change matching 'WS /live: status', none observed (other changes: WS /live: orders)
 * ok test_order_without_token_is_refused (expected change in 'POST /orders: status')
     1 change observed
```

The WebSocket is not protected (the token check is a middleware that never sees WebSockets), and a bulk discount disappeared. The full example is in [`examples/agent-claims`](https://github.com/Mic52M/pentimenti/tree/main/examples/agent-claims).

`where` is a piece of an entry title in the report, case ignored, such as `POST /orders: status` or `INSERT invoices`. A `*` stands for one path segment, as in the report's own titles: `PATCH /api/recipes/*/last-made: status`. Name the field when you can: `where="WS /live"` alone would be met by any change on that path, here the order count, even though the connection is still accepted.

`where` narrows `"same"` too: `expect("same", where="POST /login")` says the responses of the login must not change, while what it writes may.
`expect` also works as a call inside the test (`pentimenti.expect("same")` as its first line), for test classes and helpers where a decorator is awkward.

Database reads do not count for an expectation, since they have no outside effect: a refactor that rewrites a query is still `"same"`. To claim a change in a read, name it, as in `where="SELECT invoices"`.

An unmet expectation makes pentimenti exit with 1. No model judges anything: a declared change either happened or it did not.

## Install

Python 3.10 or newer, on macOS or Linux (Windows is not tested), in the same environment as your project:

```bash
pip install pentimenti
```

## Use

```bash
pentimenti                          # uncommitted changes against HEAD, with your test suite
pentimenti main                     # working files against main
pentimenti v1.2 v1.3                # two versions
pentimenti -s tests/scenario_x.py   # run only this file, on both versions
pentimenti main -- .venv/bin/python -m pytest tests/api    # choose the command
```

| Option | |
|---|---|
| `-s FILE` | Run this test file on both versions, even if it is new |
| `--tests base\|head` | Whose tests to run. Default: the old ones, so that the new code meets the old expectations and an edited test cannot hide a change. The report names the test files the change edits, which therefore did not run. With `head`, new test functions that pass on the old version too are listed: they do not test the change. Under pytest, a new test file that does not import on the old version is listed with the reason, and the other tests are still compared |
| `--all-tests` | Run every test. By default only the tests that reach the functions the change edits run (see below) |
| `--no-cache` | Run the old version again even if its results were kept from an earlier run |
| `--copy .env` | Copy an ignored file the app needs |
| `--cwd backend` | The app is in a subfolder |
| `--json FILE`, `--markdown` | For tools and for pull request comments |
| `--limit N` | Changes shown per section (default 12); `--json` always holds them all |
| `--timeout SECONDS` | Time allowed for each of the three runs |
| `--verbose` | Show the output of the tests |
| `--fail-on-risk` | Exit with 1 when the report lists a risk (see below) |
| `--fail-on-change` | Exit with 1 when behaviour changed (a change in database reads alone does not count). Unmet expectations always exit with 1, and a run that compared nothing (every scenario fails on base) exits with 2 |

Your checkout is never touched: both versions run in a temporary git worktree. The tests themselves run with your permissions, so use it on code you would run anyway. Tests that write to a shared external database will write to it three times.

### Faster on the second run

The old version's results are kept in `~/.cache/pentimenti` (or `$PENTIMENTI_CACHE`), so while you iterate on a change against the same base, only the new version runs. They are reused only with the same base commit, command, tests, scenario files, pentimenti version, environment variables, installed packages and day; the report says when they were.

The first run also learns which functions of the project each test starts (Python 3.12 or newer). From then on, when a change edits functions, only the tests that start one of them run, on both versions. A function added, removed or renamed counts as the tests that started that name, or any function of the same name it may now override. Every test runs when the change can reach any of them: other code that runs on import (module or class level statements, decorators other than `staticmethod`, `classmethod`, `property` and caches, special methods such as `__eq__`, a new module), a function that also runs outside a single test (a shared fixture, `setUpClass`, a migration), or a file other than Python code and documentation, such as a template. With `--tests base`, the change's own test files do not count, since they do not run. The report says which tests ran, or why all of them did.

Measured on commits already checked by hand, with the same report as the full run each time: on Mealie, a fix ran 21 of 3,983 tests in 3 minutes instead of 7, and 12 seconds on the second run; on Healthchecks, 7 of 1,796 tests, 2 seconds on the second run.

### PostgreSQL and parallel tests

Django's test runner makes a new test database for each run. Other apps often point their tests at one database: give it with `--fresh-db postgresql://user:password@localhost/app_pentimenti`, and pentimenti empties it before each of the three runs. It creates that database itself, and refuses to empty one it did not create.

PostgreSQL does two things on its own that would show up as changes:

- **Ids.** A sequence does not go back when a test rolls back, so the ids a test gets depend on every test before it. pentimenti starts every sequence, in each scenario, at a value that depends only on the scenario's name.
- **Row order.** A query without `ORDER BY` returns rows in the order they lie on disk, and autovacuum rearranges them, and changes query plans, at moments of its own. Run the server with autovacuum off while comparing, for example `docker run -e POSTGRES_PASSWORD=... -p 5432:5432 postgres:17 -c autovacuum=off`. The report warns when it is on.

On Mealie, `pentimenti HEAD HEAD` on PostgreSQL went from 22,597 changes with autovacuum on to 3 with it off, out of 334,000 effects. On Healthchecks it is 0, and two commits give the same report as on SQLite.

`pytest -n` (pytest-xdist) and `manage.py test --parallel` work. Under pytest-xdist, pentimenti puts each test file on the same worker, in the same order, in every run, so that what a test finds left by earlier tests does not change from run to run. On Mealie, `-n 4` halves the time (203 seconds instead of 423) with no noise, and a commit gives the same changes as a serial run.

### On pull requests

```yaml
# .github/workflows/pentimenti.yml
on: pull_request
permissions:
  contents: read
  pull-requests: write
jobs:
  pentimenti:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v7
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt
      - uses: Mic52M/pentimenti@v0
        with:
          scenarios: tests/test_claims.py   # optional: default, the project's tests
          fail-on: risk                     # optional: also fail on a risk (or: change)
```

The report goes in a comment on the pull request, updated on every push, and in the job summary. On pull requests from forks GitHub gives a read-only token, so the comment is skipped with a warning and the report stays in the job summary. The job fails when an expectation is not met, and with `fail-on` also on a risk or a change. Inputs: `base`, `head`, `scenarios`, `command`, `fail-on`, `args` (other options, such as `--cwd backend`), `comment`.

### With a coding agent

The repository holds a Claude Code plugin, in [`plugin/`](https://github.com/Mic52M/pentimenti/blob/main/plugin/README.md). Its skill teaches the agent to turn the claims of its own change into scenarios with expectations, run pentimenti, and report every claim the running code contradicts. When a turn changed Python code outside tests and pentimenti did not run, the plugin asks the agent once to check before it says the work is done; an option turns that off. It sends nothing anywhere: the plugin's README lists what it runs and stores.

```text
/plugin marketplace add Mic52M/pentimenti
/plugin install pentimenti@pentimenti-tools
```

For the Claude directory the repository holds [`plugin-skill/`](https://github.com/Mic52M/pentimenti/blob/main/plugin-skill/README.md): the same skill without the check before stopping, since the directory takes hooks only from verified organizations.

Other agents can follow the same steps: they are plain text in [`plugin/skills/pentimenti/SKILL.md`](https://github.com/Mic52M/pentimenti/blob/main/plugin/skills/pentimenti/SKILL.md). For Claude Code without the plugin, copy that folder to `.claude/skills/` in your project.

The same method, tried on five commits of a real project, is in [`examples/mealie`](https://github.com/Mic52M/pentimenti/blob/main/examples/mealie/README.md); [`examples/healthchecks`](https://github.com/Mic52M/pentimenti/blob/main/examples/healthchecks/README.md) checks a security fix whose own tests mock the part that changed.

## What it records

| | Through |
|---|---|
| Responses of your app | Django test client, Starlette/FastAPI `TestClient`, httpx ASGI transport, Werkzeug/Flask client: status, body, redirect target, cookies, the headers that change what a client does (auth, CORS, security, cache), and whether the request carried credentials |
| WebSocket | Starlette/FastAPI `TestClient`: handshake accepted or refused, messages sent back, close code |
| Database | Django ORM, SQLAlchemy: statements and their values, and whether a rollback undid a write |
| Outgoing HTTP | httpx, requests, aiohttp, pycurl (`Curl.perform`), urllib.request and http.client: address, query, body, a fingerprint of each request header, status |
| Email | Django (the HTML part too, and attachments by name, type and size), smtplib |
| Mocked calls | `unittest.mock` |
| Files and processes | Python audit events: files written, moved and deleted; programs run by `subprocess` or `os.system`, with their arguments and the environment variables the code sets (values of names with `token`, `secret`, `key`, `password` and the like as fingerprints) |

### Risks

The report opens with a verdict line, then lists under "Risks" what changes the security surface or reaches the outside world in a new way:

- a route that answered with an error before and with success now, to a request with no `Authorization` header and no cookie: a new public endpoint, or one whose check was dropped;
- a cookie that loses `HttpOnly` or `Secure`;
- a security header (CORS, CSP, HSTS, `X-Frame-Options`, ...) changed or no longer sent;
- a redirect to another host;
- a call to a host the old version never called, an email to a recipient it never wrote to, a program it never ran;
- a table the old version never deleted from.

Hosts, recipients and programs that already differ between two runs of the old version are not counted, nor those of a scenario whose old version failed before reaching them. `--fail-on-risk` turns any of them into a failed job.

## How it stays quiet

A naive comparison is useless: on Healthchecks, 95% of tests "differ" between two runs of *the same* code, because of ids, tokens and times.

1. Clock, random numbers, hash order and garbage collection are pinned, and both versions run at the same path.
2. The old version runs twice, with different seeds. Whatever differs between those two runs is ignored.
3. The new version runs once and is compared with the first run.

| Same code compared with itself | Scenarios | Effects | False changes |
|---|---|---|---|
| [Healthchecks](https://github.com/healthchecks/healthchecks) (Django), whole suite | 1,796 | 46,069 | 0 |
| [Mealie](https://github.com/mealie-recipes/mealie) (FastAPI), whole suite but e2e | 3,992 | 360,580 | 0 |

Measured on December 16, 2026, at the latest commit of each project, on one machine. Mealie first showed 38 false changes: tables rebuilt by Alembic list their constraints in an order that varies from run to run, and a zip download holds the time it was made. Both are handled now.

### Short reports

One cause often shows in many places. The report says each repetition once, and `--json` keeps every case:

- the same change on several routes is one entry, with the routes: `recipeIngredient lost 1 item [on 24 routes: …]`;
- one column or parameter whose value changes in many cases (ids that shifted because fewer rows were inserted before, or every parameter of a bulk insert after one row went missing) is one entry with the number of cases and an example.

On Mealie commit 73de46a, which stops creating a placeholder ingredient and step in new recipes, the report went from 178 entries in behaviour and 206 in reads to 19 and 16.

## Limits

- Three runs of your tests, the first time on a base. Use `-s` to keep it fast.
- When only some tests run, a change seen only by a test that was left out because it does not start the edited function (it reads data an earlier test left, say) is missed. Use `--all-tests` before merging.
- Only what the scenarios execute. Read the "Not observed" section.
- Both versions run with the packages installed in your environment, so a change of dependency versions is not observed. The report names the dependency files that changed.
- "Not observed" needs Python 3.12 or newer in the project's environment. Otherwise the report says the section is not available, and why.
- It cannot tell a bug from an intended change, unless the scenario declares what is intended with `pentimenti.expect`.
- Pure functions with no outside effect show up only through a failing test.
- Tested on SQLite and PostgreSQL (psycopg, psycopg2, asyncpg), serial and parallel. MySQL is untested.
- Tests that call real servers on the internet can get different answers from run to run. When the code sent the same request (address, query, body, and a fingerprint of each header) and only the answer differs, those calls are listed under "Outside servers" and not counted. A change in the answer's body alone is not recognised that way: mock those calls when you can.
- Database drivers used without an ORM are recorded: sqlite3, psycopg, psycopg2 and asyncpg. With psycopg2, cursors of another class (`DictCursor`, …) are not.
- A write that a rollback undoes is told from one that stays with Django, SQLAlchemy, sqlite3, asyncpg, and psycopg's `commit()` and `rollback()`. With psycopg2 used directly, and psycopg's `transaction()`, every write counts as kept.
- On PostgreSQL, rows that a query without `ORDER BY` returns can still come in another order when the program writes from several threads.
- HTML responses are shown as the text a person reads, without head, scripts and navigation. Binary responses are compared by size, except zip files, which are compared by the names and text of their files.
- Only a fixed list of response headers is recorded. Cookie values of 16 characters or more are masked (they are session tokens), so only their name and attributes are compared.
- A streamed response (Flask, with no `Content-Length`) is recorded as far as the test reads it. The body of Django's `StreamingHttpResponse` is not recorded.
- WebSockets are recorded only through Starlette's test client (not Django Channels).
- A change that should have happened and did not is invisible, unless the scenario declares it with `pentimenti.expect("change")`.
- Values learned as random are masked, so a real change in the same value can be missed. A measured duration (a `timedelta`, or a name with `duration`, `elapsed`, `latency`, `took`, `_ms` or `millis`) that moves by less than 1% is ignored, and a `timedelta`, or its text such as `0:00:00.000015`, that moves by less than 10 ms too. Two durations in whole seconds are always compared. The same goes for names made by `tempfile` (`tmp` and 8 letters or digits) and for epoch timestamps in seconds or milliseconds (2020 to 2033), in text and in JSON numbers.

## License

Apache-2.0
