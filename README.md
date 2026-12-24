# pentimenti

[![PyPI](https://img.shields.io/pypi/v/pentimenti)](https://pypi.org/project/pentimenti/)
[![Tests](https://github.com/Mic52M/pentimenti/actions/workflows/test.yml/badge.svg)](https://github.com/Mic52M/pentimenti/actions/workflows/test.yml)
[![Python](https://img.shields.io/pypi/pyversions/pentimenti)](https://pypi.org/project/pentimenti/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/Mic52M/pentimenti/blob/main/LICENSE)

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

[Why](#why) · [Install](#install) · [Use](#use) · [Pull requests](#on-pull-requests) · [Coding agents](#with-a-coding-agent) · [What it records](#what-it-records) · [How accurate it is](#how-accurate-it-is) · [Limits](#limits)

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

Then edit something and run `pentimenti` in the project's folder: it runs your pytest or Django tests on both versions. Most projects need no configuration.

To see it on a small app first, with the example above:

```bash
git clone https://github.com/Mic52M/pentimenti && cd pentimenti
python3 -m venv .venv && .venv/bin/pip install . pytest fastapi httpx sqlalchemy
PYTHON=.venv/bin/python examples/agent-claims/run.sh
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
| `--confirm` | When something changed, run the new version once more and count only the changes that show again; a note names the others. For apps where threads or concurrent tasks finish in an order of their own. The extra run happens only when there is a change |
| `--no-cache` | Run the old version again even if its results were kept from an earlier run |
| `--keep-recordings FOLDER` | Save what the runs recorded in a new folder, which only you can read: it holds what your tests send and receive |
| `--copy .env` | Copy a file or folder that git ignores and the app needs. When no test can start, the message names the ones left out |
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
| Responses of your app | Django test client, Starlette/FastAPI `TestClient`, httpx ASGI transport, Werkzeug/Flask client: status, body, redirect target, cookies, headers (not those derived from the body or that measure time), and whether the request carried credentials |
| Sessions | What a request leaves in the session: Django, Flask's signed cookie, Starlette's `SessionMiddleware` |
| Command line | Click and Typer test runners: exit code and output |
| WebSocket | Starlette/FastAPI `TestClient`: handshake accepted or refused, messages sent back, close code |
| Database | Django ORM, SQLAlchemy, and the drivers used directly (sqlite3, psycopg, psycopg2, asyncpg, PyMySQL, mysqlclient, MySQL Connector/Python, aiomysql): statements and their values, and whether a rollback undid a write |
| Outgoing HTTP | httpx, requests, aiohttp, urllib3, pycurl (`Curl.perform`), urllib.request and http.client: address, query, body, a fingerprint of each request header, status |
| Email | Django (the HTML part too, and attachments by name, type and size), smtplib |
| Mocked calls | `unittest.mock` |
| Queues, stores, cloud | Celery tasks sent, Redis commands that write (redis-py, sync and async, pipelines), AWS calls (boto3, botocore) |
| Sockets | Connections the app's own code opens with `socket` or `asyncio.open_connection`: address and what it sends |
| Files and processes | Python audit events: files written (with their content), moved, deleted, and their permissions; programs run by `subprocess` or `os.system`, with their arguments and the environment variables the code sets (values of names with `token`, `secret`, `key`, `password` and the like as fingerprints) |
| Logs | What the app's own code logs with `logging`, at the levels that are on; not what libraries log |

### Risks

The report opens with a verdict line, then lists under "Risks" what changes the security surface or reaches the outside world in a new way:

- a route that answered with an error before and with success now, to a request with no `Authorization` header and no cookie: a new public endpoint, or one whose check was dropped;
- a cookie that loses `HttpOnly` or `Secure`;
- a security header (CORS, CSP, HSTS, `X-Frame-Options`, ...) changed or no longer sent;
- a redirect to another host;
- a call to a host the old version never called, an email to a recipient it never wrote to, a program it never ran;
- a table the old version never deleted from.

Hosts, recipients and programs that already differ between two runs of the old version are not counted, nor those of a scenario whose old version failed before reaching them. `--fail-on-risk` turns any of them into a failed job.

## How accurate it is

A naive comparison is useless: on Healthchecks, 95% of tests "differ" between two runs of *the same* code, because of ids, tokens and times.

1. Clock, random numbers, hash order and garbage collection are pinned, and both versions run at the same path.
2. The old version runs twice, with different seeds. Whatever differs between those two runs is ignored.
3. The new version runs once and is compared with the first run.

**False changes.** Whole test suites compared with themselves, which must show nothing:

| App | Scenarios | Effects compared | False changes |
|---|---|---|---|
| Healthchecks (Django) | 1,806 | 46,704 | 0 |
| Baby Buddy (Django) | 580 | 132,055 | 0 |
| linkding (Django), three times | 1,380 | 40,947 | 0 |
| Mealie (FastAPI) | 3,992 | 345,443 | 0 |
| FastAPI template, full stack | 58 | 408 | 0 |
| CTFd (Flask), in order and in random order | 760 | 181,090 | 0 |
| HTTPie (command line) | 1,028 | 9,325 | 0 |
| Healthchecks on MariaDB | 1,806 | 46,777 | 0 |
| Radicale (CalDAV server) | 1,591 | 650,902 | 0 |
| cookiecutter (command line) | 383 | 4,323 | 0 |
| beets (command line, tests in random order) | 3,069 | 121,969 | 0, and 2 reads by a thread |
| Kinto (Pyramid, on PostgreSQL, Redis and memcached) | 2,486 | 22,624 | 1, a time in milliseconds |
| datasette (ASGI), with `--confirm` | 5,576 | 791,781 | 0 (see [limits](#limits)) |

**Missed changes.** Two measures. In the first, a script alters one effect at a time in what those test suites recorded (a write that is gone, another value, a field missing from a response), and the comparison must say so:

| App | Altered | Reported | Vary by themselves | Silent |
|---|---|---|---|---|
| Healthchecks | 3,869 | 3,860 | 8 | 1 |
| Healthchecks on MariaDB | 3,869 | 3,862 | 7 | 0 |
| Baby Buddy | 2,989 | 2,961 | 26 | 2 |
| linkding | 3,344 | 3,343 | 1 | 0 |
| Mealie | 3,472 | 3,413 | 59 | 0 |
| FastAPI template | 199 | 197 | 2 | 0 |
| CTFd | 3,995 | 3,994 | 1 | 0 |
| HTTPie | 1,000 | 988 | 2 | 10 |
| datasette | 3,987 | 3,924 | 1 | 62 |
| Kinto | 1,201 | 1,201 | 0 | 0 |
| beets | 2,853 | 2,849 | 0 | 4 |
| cookiecutter | 431 | 431 | 0 | 0 |
| Radicale | 1,000 | 1,000 | 0 | 0 |
| **Total** | 32,209 | 32,023 | 107 | 79 |

"Vary by themselves" are values that already differ between the two runs of the old version, so there is nothing to compare them with. Of the 79 silent ones, 59 are database reads of datasette that already run more or fewer times by chance, which a note names, and 10 are answers of outside servers, which are listed apart.

The second goes through the whole tool: 136 small edits made at random by a script in three of those apps, one at a time: 112 were reported, 13 fell on lines that no test runs (and the report said so), 2 gave the same value as before. The other 9 were silent; read one by one, they change nothing the tests could see. Of 43 changes written by hand as those a reviewer would want to see, 36 are reported and 7 are among the [limits](#limits).

One machine, December 2026. An app unlike these can still surprise it: [say so](https://github.com/Mic52M/pentimenti/issues/new/choose) if yours does. The log of every defect found, with its cause, is in [`docs/ITERATIONS.md`](https://github.com/Mic52M/pentimenti/blob/main/docs/ITERATIONS.md).

### Short reports

One cause often shows in many places. The report says each repetition once, and `--json` keeps every case:

- the same change on several routes is one entry, with the routes: `recipeIngredient lost 1 item [on 24 routes: …]`;
- one column or parameter whose value changes in many cases (ids that shifted because fewer rows were inserted before, or every parameter of a bulk insert after one row went missing) is one entry with the number of cases and an example.

On Mealie commit 73de46a, which stops creating a placeholder ingredient and step in new recipes, the report went from 178 entries in behaviour and 206 in reads to 19 and 16.

## Limits

### Before you run it

- Three runs of your tests, the first time on a base. Use `-s` to keep it fast.
- Both versions run with the packages installed in your environment, so a change of dependency versions is not observed. The report names the dependency files that changed.
- If the project is written for a newer Python than the one that runs pentimenti, the files it cannot parse are named, every test runs, and which of their lines ran is not known. Install pentimenti in the project's environment.
- "Not observed" needs Python 3.12 or newer in the project's environment. Otherwise the report says the section is not available, and why.
- Tested on SQLite, PostgreSQL (psycopg, psycopg2, asyncpg), MariaDB 10.11 and MySQL 8.0, serial and, for the first two, parallel.
- Tests that call real servers on the internet can get different answers from run to run. When the code sent the same request (address, query, body, and a fingerprint of each header) and only the answer differs, those calls are listed under "Outside servers" and not counted. A change in the answer's body alone is not recognised that way: mock those calls when you can.

### What it cannot see

- When only some tests run, a change seen only by a test that was left out because it does not start the edited function (it reads data an earlier test left, say) is missed. Use `--all-tests` before merging.
- Only what the scenarios execute. Read the "Not observed" section.
- It cannot tell a bug from an intended change, unless the scenario declares what is intended with `pentimenti.expect`.
- Pure functions with no outside effect show up only through a failing test.
- Database drivers used without an ORM, other than those in [the table](#what-it-records), are not recorded: asyncmy, `mysql.connector.aio` and `mariadb` among them. With psycopg2, neither are cursors of a class of your own that overrides `execute`.
- A write that a rollback undoes is told from one that stays with Django, SQLAlchemy, sqlite3, asyncpg, and psycopg's `commit()` and `rollback()`. With psycopg2 used directly, and psycopg's `transaction()`, every write counts as kept.
- A streamed response (Flask, with no `Content-Length`) is recorded as far as the test reads it. The body of Django's `StreamingHttpResponse` is not recorded.
- WebSockets are recorded only through Starlette's test client (not Django Channels).
- A change that should have happened and did not is invisible, unless the scenario declares it with `pentimenti.expect("change")`.
- Not recorded: what is printed, changes to `os.environ`, waits, exceptions the app handles itself, Django's cache unless it is on Redis, the order of database writes and of the same lines of a log, `loguru` and `structlog`, what is added to an existing file when tests run in parallel (the workers share the app's logs). TLS connections opened by hand show their address, not what they send.
- HTML responses are shown as the text a person reads, without head, scripts and navigation. Binary data is compared by a fingerprint, except zip files, which are compared by the names and text of their files, and SQLite databases, whose content is not recorded: their queries are.

### What it leaves out so as not to report false changes

- On PostgreSQL, rows that a query without `ORDER BY` returns can still come in another order when the program writes from several threads.
- Response headers derived from the body or that measure time (`Content-Length`, `ETag`, `Date`, `Vary`, `Server-Timing`, ...) are not recorded. Cookie values of 16 characters or more are masked (they are session tokens), so only their name and attributes are compared.
- The clock starts at the same instant in every run, but it ticks. A time is a change only when it moves by more than the test took, plus 15 seconds: an expiry of 30 days instead of 1 shows, one of 70 seconds instead of 60 does not. Fourteen digits that make a real date (`20261222115204`, `20261222_115204`) are read as a time.
- A value that differs between the two runs of the old version is random, and is not compared, except for its length when it moves by more than a fifth. In a page, the lines that hold such a value are left out and the others are compared; in the report it reads `<varies>`. Of a password hash the salt and the digest are left out, not the algorithm and its cost. A value that looks random but is the same in both, such as a price's id or a fixed uuid, is compared.
- A number in an SQL parameter that is another one at every run in some scenario, and has decimals or a name that says duration or time, is taken for a clock: that parameter of that statement is not compared in any scenario.
- A measured duration (a `timedelta`, or a name with `duration`, `elapsed`, `latency`, `took`, `_ms` or `millis`, unless it also says `timeout`, `max`, `limit` and the like) that moves by less than 1% is ignored, and a `timedelta`, or its text such as `0:00:00.000015`, that moves by less than 10 ms too, as does what a mocked `timer` or `timing` is told in fractions of a second. A measure under a name that does not say so (`'t': 2` in Kinto's logs) is a change. Two durations in whole seconds are always compared.
- The next three rules hold only where chance decides. When the counts follow the random seed (a test that creates a random number of rows), the new version, which has the seed of the first run, must give the same ones. The report tells the two apart by whether it does so wherever the two runs of the old version differ.
- A database read that runs more or fewer times by itself (a cache that lasts a second, one connection per thread) in two scenarios or more is not counted when head differs in up to twice as many. A note names those reads and says in how many scenarios they varied. Writes are always counted.
- When the two runs of the old version show an effect moving by itself from one scenario to the next, as with a thread that no test waits for, the same kind of effect moving that way on the new version is not counted. A note names it.
- A statement that runs a different number of times in the two runs of the old version may run as many times as in either on the new one.
- Calls to a server on the same machine that got no connection, when the same call is made again later in the scenario, are left out: how many it takes for a server to be ready is a matter of time. A `GET` repeated with the same answer counts once, if the two runs of the old version already repeated it a different number of times.
- The same calls, programs or messages made from several threads are not compared in their order. What a loop repeats ten times or more, and not as many in both runs of the old version, is compared by what it does, not by how many times.
- On MySQL and MariaDB automatic ids do not go back when a test rolls back. An `id`, a column ending in `_id` or the text of a Django object (`Flip object (95)`) that moves by no more than the rows inserted before it, more or less than in the old version, is not a change.
- The date of a file is the machine's own, not the pinned one: it is compared from the start of the scenario.
- A key or a certificate in PEM form is masked whole. One that is the same in both runs of the old version is still compared.
- Numbers in the names of SQL parameters are counted again from 1 in each statement. A new field of a JSON response whose name differs only by a number from fields that vary by themselves is not reported.
- What is a matter of chance half of the time (how many threads are alive, in what order concurrent calls finish) can come out the same in both runs of the old version and not in the new one, and is then reported. On datasette, whose debug pages list both, that is 1.4 scenarios of 5,576 on average, and 0.6 with `--confirm`.
- Automatic keys (`id`) shift when an earlier row is added or removed, so when any test inserts more or fewer rows a changed `id` alone is not reported, except in an `INSERT` that gives it.

## Contributing

A case where pentimenti is wrong, a change that did not happen or one it did not see, is the most useful thing you can send: [open an issue](https://github.com/Mic52M/pentimenti/issues/new/choose). [CONTRIBUTING.md](https://github.com/Mic52M/pentimenti/blob/main/CONTRIBUTING.md) says how to work on the code, [SECURITY.md](https://github.com/Mic52M/pentimenti/blob/main/SECURITY.md) what it keeps on disk, and [CHANGELOG.md](https://github.com/Mic52M/pentimenti/blob/main/CHANGELOG.md) what changed.

## License

Apache-2.0
