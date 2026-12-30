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

[Try it](#try-it) · [Why](#why) · [How it works](#how-it-works) · [Use](#use) · [Pull requests](#on-pull-requests) · [Coding agents](#with-a-coding-agent) · [What it records](#what-it-records) · [How accurate it is](#how-accurate-it-is) · [Limits](#limits) · [Reference](https://github.com/Mic52M/pentimenti/blob/main/docs/REFERENCE.md)

## Try it

```bash
uvx pentimenti --demo        # or: pip install pentimenti && pentimenti --demo
```

In a few seconds, on a small shop made for it, with nothing else to install: a commit says it only rounds the totals, its tests pass, and the report shows what else it does.

```text
RISKS
 * emails a new recipient: orders@old-partner.example  [2 scenarios]

DATABASE WRITES
 * UPDATE stock: left_ has a new value (case 1 of 2)  [1 scenario, e.g. test_a_total_with_many_decimals]
     was: left_ - 3
     now: left_ - 1
```

Then on your project: edit something and run `uvx pentimenti` in its folder. It finds the environment the tests run in, and says which one it uses.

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

## How it works

```text
             your tests, or one scenario
                        |
      +-----------------+-----------------+
      v                 v                 v
 old version       old version       new version
 (first run)       (second run)           |
      |                 |                 |
      +--- compared ----+                 |
      |  what differs here varies         |
      |  by itself, and is left out       |
      |                                   |
      +------------ compared -------------+
                        |
                        v
     responses, database writes, emails, calls, files
          that the change makes different
```

Everything runs on your machine, in a temporary copy of the project, and pentimenti sends nothing anywhere. No model takes part in it.

## Install

Python 3.10 or newer, on macOS or Linux (Windows is not tested), with pytest or Django tests. Either:

- **outside the project**, with `uvx pentimenti` or `pipx install pentimenti`. It runs the tests with the project's own environment: `.venv`, `venv` or `env` in its folder, the one of Poetry or Pipenv, or the active one;
- **inside it**, with `pip install pentimenti` where the tests run.

Most projects need no configuration. `pentimenti --init` checks that the tests can be listed, and writes the [GitHub workflow](#on-pull-requests).

## Use

```bash
pentimenti                          # uncommitted changes against HEAD, with your test suite
pentimenti main                     # working files against main
pentimenti v1.2 v1.3                # two versions
pentimenti -s tests/scenario_x.py   # run only this file, on both versions
pentimenti main -- .venv/bin/python -m pytest tests/api    # choose the command
```

Every option is in the [reference](https://github.com/Mic52M/pentimenti/blob/main/docs/REFERENCE.md). The ones to know:

- `--tests head` runs the change's own tests on both versions. By default the old ones run, so that an edited test cannot hide a change.
- `--fail-on-risk` and `--fail-on-change` exit with 1, for CI. An unmet expectation always does.
- `--copy .env` brings along a file that git ignores and the app needs.
- `--watch billing:charge` also records the calls to a function of yours.

While you iterate on a change only the new version runs again, and only the tests that reach the functions you edited: on a commit of Mealie, 21 tests of 3,983 ([how it chooses](https://github.com/Mic52M/pentimenti/blob/main/docs/REFERENCE.md#faster-on-the-second-run)).

What a project always needs goes in its `pyproject.toml`, for everyone and for CI:

```toml
[tool.pentimenti]
command = ".venv/bin/python -m pytest -q tests/api"
base = "main"
fail-on = "risk"
```

Your checkout is never touched: both versions run in a temporary git worktree. The tests themselves run with your permissions, so use it on code you would run anyway. Tests that write to a shared external database will write to it three times.

### On pull requests

`pentimenti --init` writes this for your project, with the steps that install it as its own files say (uv, Poetry, Pipenv, requirements files or `pyproject.toml`), and replaces no file:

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

The same method, tried on five commits of a real project, is in [`examples/mealie`](https://github.com/Mic52M/pentimenti/blob/main/examples/mealie/README.md); [`examples/healthchecks`](https://github.com/Mic52M/pentimenti/blob/main/examples/healthchecks/README.md) checks a security fix whose own tests mock the part that changed. [`examples/regressions`](https://github.com/Mic52M/pentimenti/blob/main/examples/regressions/README.md) runs it on four commits of RomM, Datasette and beets that caused a problem.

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
| Logs | What the app's own code logs with `logging`, `loguru` or `structlog`, at the levels that are on; not what libraries log |

### Risks

The report opens with a verdict line, then lists under "Risks" what changes the security surface, reaches the outside world in a new way, or fails without a test going red:

- a route that answered with an error before and with success now, to a request with no `Authorization` header and no cookie: a new public endpoint, or one whose check was dropped;
- a cookie that loses `HttpOnly` or `Secure`;
- a security header (CORS, CSP, HSTS, `X-Frame-Options`, ...) changed or no longer sent;
- a redirect to another host;
- a call to a host the old version never called, an email to a recipient it never wrote to, a program it never ran;
- a table the old version never deleted from;
- an error in the app's log that the old version did not write there: often one that the app catches, so no test fails.

Hosts, recipients and programs that already differ between two runs of the old version are not counted, nor those of a scenario whose old version failed before reaching them. `--fail-on-risk` turns any of them into a failed job.

## How accurate it is

A naive comparison is useless: on Healthchecks, 95% of tests "differ" between two runs of *the same* code, because of ids, tokens and times. pentimenti is measured on both ways of being wrong, on whole test suites of real projects:

- **False changes.** 21 suites compared with themselves, 35,881 scenarios and 3.9 million effects: 18 show nothing at all. The exceptions: one time in milliseconds on Kinto, two reads by a thread on beets, and on datasette a scenario or two of 5,576 that chance decides.
- **Missed changes.** 33,166 effects altered one at a time in what those suites recorded: 32,969 reported, 107 that already vary by themselves, 90 silent, most of them database reads that run by chance.

The tables, the second measure and how each was made are in [ACCURACY.md](https://github.com/Mic52M/pentimenti/blob/main/docs/ACCURACY.md); every defect found so far, with its cause, in [ITERATIONS.md](https://github.com/Mic52M/pentimenti/blob/main/docs/ITERATIONS.md). One machine, December 2026: an app unlike these can still surprise it.

## Limits

The ones that matter most; [the others](https://github.com/Mic52M/pentimenti/blob/main/docs/LIMITS.md) are worth reading before you rely on it.

- It sees only what the scenarios execute. The report lists the changed lines that never ran.
- It cannot tell a bug from an intended change, unless the scenario declares what is intended with `pentimenti.expect`.
- Pure functions with no outside effect show up only through a failing test, or by naming them with `--watch`.
- Both versions run with the packages installed now: what a new version of a dependency does is not observed.
- What differs between two runs of the old version is not compared: a change hidden inside a random value stays hidden.

## Contributing

A case where pentimenti is wrong, a change that did not happen or one it did not see, is the most useful thing you can send: [open an issue](https://github.com/Mic52M/pentimenti/issues/new/choose). [CONTRIBUTING.md](https://github.com/Mic52M/pentimenti/blob/main/CONTRIBUTING.md) says how to work on the code, [SECURITY.md](https://github.com/Mic52M/pentimenti/blob/main/SECURITY.md) what it keeps on disk, and [CHANGELOG.md](https://github.com/Mic52M/pentimenti/blob/main/CHANGELOG.md) what changed.

## License

Apache-2.0
