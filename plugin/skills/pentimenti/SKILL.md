---
name: pentimenti
description: Show what a Python code change makes the app do differently (database writes, API responses, emails, outgoing calls) and check the claims made about it. Use after finishing a change in a Django, FastAPI or Flask project, before saying it is done, and when reviewing a pull request.
argument-hint: "[base revision] [claims to check]"
---

# pentimenti

`pentimenti` runs the old and the new code on the same scenario and lists the effects that differ. You write the scenario. The tool reports facts, so do not guess what changed: run it.

## Steps

0. **Check that it is installed**: `pentimenti --version`, or the same command from the project's virtualenv (`.venv/bin/pentimenti`). It can be in the project's environment or outside it: from outside it finds the environment the tests run in and says which one. If it is missing, tell the person how to install it (`pipx install pentimenti` or `uv tool install pentimenti`, which leave the project's environment alone) and stop there: do not install packages without their go-ahead.
1. **Read the change and its claims.** `git diff` for uncommitted work, `git diff BASE HEAD` for a pull request. List the paths a user can take through the changed lines, including the refusals (wrong user, missing field, empty list). Then list every claim made about the change: in the commit message, the pull request description, or your own summary ("unauthenticated requests are refused", "the total now includes tax", "nothing else changes").
2. **Run the project's own tests first**: plain `pentimenti` for uncommitted work, `pentimenti BASE HEAD` for two versions (add `-- .venv/bin/python -m pytest -q tests/near_the_change` if the whole suite takes too long). Keep the part "Not observed": for each group of changed lines that no test ran, it gives the function, the conditions on the way there, and a test that starts the function already. A report that shows no change and lists such lines says nothing about them.
3. **Write one scenario file** in the project's tests folder, for example `tests/scenario_tmp_orders.py`, with one test function per path:
   - Start with the lines under "Not observed": one scenario for each condition named there, copied from the test it names.
   - A line that ran may have run with one kind of data only. For the paths that matter, vary what the changed code reads: who asks (the owner, another user, nobody, someone barred from part of the data), how many (none, one, several), each way in (page, API, command and each of its options, scheduled task), and the settings the project ships with, not only those of its tests.
   - When the change renames, removes or returns something differently, find who uses it (`grep`), and write one scenario for each use, through the public API.
   - Reuse the project's fixtures (`client`, logged-in user, factories). Look at a nearby test first.
   - Act through the public API and finish by reading the result back, so that the final state is in the report.
   - Do not assert anything about the new behaviour. The old version runs the same file.
   - Turn each claim into a declared expectation on the scenario that exercises it:
     ```python
     import pentimenti

     @pentimenti.expect("change", where="WS /v1/session")   # the claim says this behaviour changes
     def test_websocket_without_credentials(client): ...

     @pentimenti.expect("same")                              # the claim says this must not move
     def test_websocket_with_cookie(client): ...
     ```
     `where` is a piece of the effect titles in the report, such as `POST /orders: status` or `INSERT invoices`. A `*` stands for one path segment (`/api/recipes/*/last-made`). For a claim that something is now refused, name the field (`: status`): a bare path is met by any change on it. `where` narrows `"same"` too: `expect("same", where="POST /login")` allows the internals to change but not the responses. With pytest, `@pytest.mark.pentimenti("change", where=...)` does the same without the import; a call to `pentimenti.expect(...)` inside the test works too.
   - Do not use names that only exist in the new version.
   - With unittest or Django, every test class the scenario file holds runs, including one imported by name or inherited from: subclassing a project test case reruns all its tests. Subclass the project's base case that has no tests of its own, and copy the `setUp` you need.
   - For a `"same"` claim, use fixtures created for each test (function scope). A user or household kept across tests carries what earlier scenarios wrote, so a change declared in one scenario shows up in the next.
4. **Run it.**
   ```bash
   pentimenti -s tests/scenario_tmp_orders.py                      # uncommitted work against HEAD
   pentimenti BASE HEAD -s tests/scenario_tmp_orders.py            # two versions
   pentimenti -s tests/scenario_tmp_orders.py -- .venv/bin/python -m pytest -q    # explicit command
   ```
   If `pyproject.toml` has a `[tool.pentimenti]` table, its options (command, base, files to copy) apply by themselves: name HEAD to compare uncommitted work with the last commit when the table sets another base. Do not add `ignore` rules to it to make a report clean: that is the person's choice. When a claim is about a call that pentimenti does not record, or a function with no outside effect, add `--watch package.module:function`.
   For Django without pytest the command is detected. The scenario file must match the `test*.py` pattern there.
5. **Go on until the lines that matter ran.** Run again after each addition: lines still under "Not observed" need another scenario. When one stays out of reach, say which and why. Then read every change the report shows, and ask of each one: did the change say so? A value that is new on a page, a call that no longer happens and a scenario that now fails are findings even when no expectation covers them.
6. **Read the run of the project's own tests with care.** It finds side effects far from the change. It runs the old tests on both versions; tests you edited are named in a note and did not run. Add `--tests head` to run yours on both: a new test that passes on the old version too does not test the change; one marked "its effects changed, yet it passes on both" misses an assertion on the change it causes: add it. A test that now passes only because the old version lacks the name it imports (`was ImportError`, `was AttributeError`) tests new code, not what users see: cover that path with a scenario through the public API. The same holds for a file listed under "New tests that cannot run on base". If the report says some changes may come from data that scenarios which went further left behind, run one of the later scenarios on its own (or use the `--ignore=` it gives) before you report them. The first run on a base is the slow one: later runs reuse the old version's results and, when the change only edits function bodies, run only the tests that start an edited function. The report says which ran ("Only the 7 of 1796 tests…"). Before you say the change is safe to merge, run once with `--all-tests`: a test left out can still see the change through data another test left.
7. **Report to the person**, in this order:
   - every expectation that was not met: a claim the running code contradicts. Say so plainly, even if you made the claim. Before you trust a scenario that disproves a claim, check that it really exercises it: the claim may be right and the scenario wrong
   - every item under "Risks" the task did not ask for: a route now answered without credentials, a cookie or security header weakened, a new outside host, a new email recipient, a new delete
   - what users or data will see differently, with the before and after values
   - anything the task did not ask for
   - what was not observed

   Never write "no side effects". Write "no other change observed in N scenarios".
8. **Delete the scenario file**, unless the person wants to keep it as a test.

## When it goes wrong

- *no test ran*: run the same command by hand. Usually the interpreter is not the project's one, or an ignored file is missing (`--copy .env`).
- *times show up as changes*: the report says that the clock is not pinned, and what to do: install `time-machine` in the project's environment, or run pentimenti with the project's version of Python.
- *the tests need a variable*: set it on the command line; `env` in `[tool.pentimenti]` keeps it for everyone, if the person wants that.
- *the same line changes at every run*: run `pentimenti HEAD HEAD`. What appears there is noise. Say so and ignore it.
- *the tests use one PostgreSQL database that is not recreated for each run* (not Django's test runner): add `--fresh-db postgresql://user:password@host/app_pentimenti`, with the name of a database that does not exist yet, and point the app at it.
- *rows in another order on PostgreSQL*, or the report warns about autovacuum: the server rearranges rows on its own. Run it with `-c autovacuum=off` while comparing, and treat order changes as noise until then.
