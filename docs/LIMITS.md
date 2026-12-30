# Limits

What pentimenti cannot see, and what it leaves out on purpose. If your case is not here, [say so](https://github.com/Mic52M/pentimenti/issues/new/choose).

## Before you run it

- Three runs of your tests, the first time on a base. Use `-s` to keep it fast.
- Each run has a temporary folder of its own. What the tests make directly in `/tmp`, by name, is removed after each run, since the next would find it; what was there before stays.
- Both versions run with the packages installed in your environment, so a change of dependency versions is not observed. The report names the dependency files that changed.
- If the project is written for a newer Python than the one that runs pentimenti, the files it cannot parse are named, every test runs, and which of their lines ran is not known. Install pentimenti in the project's environment, or give `uvx` the project's Python: `uvx --python 3.14 pentimenti`.
- Outside the project's environment, the clock is pinned with the `time-machine` that came with pentimenti, which works only on the Python it was made for. When the project has another one, a note says so and gives the command to use.
- "Not observed" needs Python 3.12 or newer in the project's environment. Otherwise the report says the section is not available, and why.
- Tested on SQLite, PostgreSQL (psycopg, psycopg2, asyncpg), MariaDB 10.11 and MySQL 8.0, serial and, for the first two, parallel.
- A test that measures memory, or counts the objects alive, can fail under pentimenti alone: what it records stays in memory until the test ends, and garbage collection waits for that too.
- The clock of the program is pinned, that of the database is not: `now()` and `CURRENT_TIMESTAMP` give the real time. A test that compares the two within hours, such as a cache that lasts 60 seconds, can fail under pentimenti, on both versions. It is then compared up to where it fails, and a note says so. On Redash, 3 tests of 1,094.
- Tests that call real servers on the internet can get different answers from run to run. When the code sent the same request (address, query, body, and a fingerprint of each header) and only the answer differs, those calls are listed under "Outside servers" and not counted. A change in the answer's body alone is not recognised that way: mock those calls when you can.

## What it cannot see

- When only some tests run, a change seen only by a test that was left out because it does not start the edited function (it reads data an earlier test left, say) is missed. Use `--all-tests` before merging.
- Only what the scenarios execute. Read the "Not observed" section.
- It cannot tell a bug from an intended change, unless the scenario declares what is intended with `pentimenti.expect`.
- Pure functions with no outside effect show up only through a failing test, or when [`--watch`](REFERENCE.md#watch-your-own-functions) names them. A watched call shows its arguments, not its result.
- Database drivers used without an ORM, other than those in [the table](../README.md#what-it-records), are not recorded: asyncmy, `mysql.connector.aio` and `mariadb` among them. With psycopg2, neither are cursors of a class of your own that overrides `execute`. `--watch` can name the function of yours that calls them.
- A write that a rollback undoes is told from one that stays with Django, SQLAlchemy, sqlite3, asyncpg, and psycopg's `commit()` and `rollback()`. With psycopg2 used directly, and psycopg's `transaction()`, every write counts as kept.
- A streamed response (Flask, with no `Content-Length`) is recorded as far as the test reads it. The body of Django's `StreamingHttpResponse` is not recorded.
- WebSockets are recorded only through Starlette's test client (not Django Channels).
- A change that should have happened and did not is invisible, unless the scenario declares it with `pentimenti.expect("change")`.
- Not recorded: what is printed, changes to `os.environ`, waits, exceptions the app handles itself, how many times a mock in place of `time.time` or another clock of `time` is read, Django's cache unless it is on Redis, the order of database writes and of the same lines of a log, what is added to an existing file when tests run in parallel (the workers share the app's logs). TLS connections opened by hand show their address, not what they send.
- HTML responses are shown as the text a person reads, without head, scripts and navigation. Binary data is compared by a fingerprint, except zip files, which are compared by the names and text of their files, and SQLite databases, whose content is not recorded: their queries are.

## What it leaves out so as not to report false changes

- What the project itself says not to count, with an [`ignore` rule](REFERENCE.md#changes-not-to-count). The report names it each time.
- The order of a `set` of objects depends on where they are in memory, so any change of the code can turn it around. An app that lists one as it comes shows the same items in another order: on a commit of llm, the output of `llm plugins`.
- On PostgreSQL, rows that a query without `ORDER BY` returns can still come in another order when the program writes from several threads.
- Response headers derived from the body or that measure time (`Content-Length`, `ETag`, `Date`, `Vary`, `Server-Timing`, ...) are not recorded. Cookie values of 16 characters or more are masked (they are session tokens), so only their name and attributes are compared.
- The clock starts at the same instant in every run, but it ticks. A time is a change only when it moves by more than the test took, plus 15 seconds: an expiry of 30 days instead of 1 shows, one of 70 seconds instead of 60 does not. Fourteen digits that make a real date (`20261222115204`, `20261222_115204`) are read as a time.
- A value that differs between the two runs of the old version is random, and is not compared, except for its length when it moves by more than a fifth. In a page, the lines that hold such a value are left out and the others are compared; in the report it reads `<varies>`. Of a password hash the salt and the digest are left out, not the algorithm and its cost. A value that looks random but is the same in both, such as a price's id or a fixed uuid, is compared.
- A number in an SQL parameter that is another one at every run in some scenario, and has decimals or a name that says duration or time, is taken for a clock: that parameter of that statement is not compared in any scenario.
- A measured duration (a `timedelta`, or a name with `duration`, `elapsed`, `latency`, `took`, `_ms` or `millis`, unless it also says `timeout`, `max`, `limit` and the like) that moves by less than 1% is ignored, and a `timedelta`, or its text such as `0:00:00.000015`, and a number whose name says milliseconds, that moves by less than 10 ms too, as does what a mocked `timer` or `timing` is told in fractions of a second. A measure under a name that does not say so (`'t': 2` in Kinto's logs) is a change. Two durations in whole seconds are always compared.
- The next three rules hold only where chance decides. When the counts follow the random seed (a test that creates a random number of rows), the new version, which has the seed of the first run, must give the same ones. The report tells the two apart by whether it does so wherever the two runs of the old version differ.
- A database read that runs more or fewer times by itself (a cache that lasts a second, one connection per thread) in two scenarios or more is not counted when head differs in up to twice as many. A note names those reads and says in how many scenarios they varied. Writes are always counted.
- When the two runs of the old version show an effect moving by itself from one scenario to the next, or up to three later, as with a thread or a queue that no test waits for, the same kind of effect moving that way on the new version, and no further, is not counted; nor, then, is a database read that moves to the next one. A note names them.
- A log line that is there or not by itself in two scenarios or more, numbers and random values aside, is not counted when head differs in up to twice as many, as for the reads above, unless head gives what the first run gave wherever the two old ones differ. A note names the log.
- A statement that runs a different number of times in the two runs of the old version may run as many times as in either on the new one.
- Calls to a server on the same machine that got no connection, when the same call is made again later in the scenario, are left out: how many it takes for a server to be ready is a matter of time. A `GET` repeated with the same answer counts once, if the two runs of the old version already repeated it a different number of times.
- The same calls, programs or messages made from several threads are not compared in their order. What a loop repeats ten times or more, and not as many in both runs of the old version, is compared by what it does, not by how many times. In a scenario where a database read is repeated like that, as when a test waits for another program, the number of times of its other reads is not compared either.
- A name in the text of an SQL statement that ends with five digits or more, or with 8 to 32 hexadecimal ones after a `_`, and is another one at every run (`lambda_140232`, `log_new_048a907c18b8`), is compared without them.
- Automatic ids do not go back when a test rolls back on MySQL and MariaDB, nor after a Django `TransactionTestCase` on SQLite. There an `id`, a column ending in `_id` or the text of a Django object (`Flip object (95)`) that moves by no more than the rows inserted before it, more or less than in the old version, is not a change.
- The date of a file is the machine's own, not the pinned one: it is compared from the start of the scenario.
- A file that `logging` or `loguru` writes is recorded as written, without its content: its lines are recorded as logs, so a change of its format alone is not reported.
- In a file of JSON written in one of the usual styles, the order of the keys of an object is not compared.
- A measure said in words (`3 rows in 0.01s`) may move by 50 ms, or by 10 when it is in whole milliseconds.
- A key or a certificate in PEM form is masked whole. One that is the same in both runs of the old version is still compared.
- Numbers in the names of SQL parameters are counted again from 1 in each statement. A new field of a JSON response whose name differs only by a number from fields that vary by themselves is not reported.
- What is a matter of chance half of the time (how many threads are alive, in what order concurrent calls finish) can come out the same in both runs of the old version and not in the new one, and is then reported. When it is something that the old version does more or fewer times in its two runs, head runs once more, and the change counts only if it shows again. On datasette, whose debug pages list both, that is 1.4 scenarios of 5,576 on average, and 0.6 with `--confirm`.
- Automatic keys (`id`) shift when an earlier row is added or removed, so when any test inserts more or fewer rows a changed `id` alone is not reported, except in an `INSERT` that gives it.
