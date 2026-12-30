# How accurate it is

A naive comparison is useless: on Healthchecks, 95% of tests "differ" between two runs of *the same* code, because of ids, tokens and times.

1. Clock, random numbers, hash order and garbage collection are pinned, and both versions run at the same path.
2. The old version runs twice, with different seeds. Whatever differs between those two runs is ignored.
3. The new version runs once and is compared with the first run. When what changed can vary by itself, it runs once more, and that counts only if it shows again.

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
| Bugsink (Django) | 947 | 28,590 | 0 |
| datasette (ASGI), with `--confirm` | 5,576 | 791,781 | 0 (see [limits](LIMITS.md)) |
| llm (command line and library) | 1,617 | 1,151,831 | 0 |
| sqlite-utils (command line and library) | 1,905 | 73,355 | 0 |
| django-oauth-toolkit (Django) | 2,925 | 65,722 | 0 |
| Redash (Flask, on PostgreSQL and Redis) | 1,094 | 81,239 | 0 |
| Flagsmith (Django, on PostgreSQL), two folders of its tests | 593 | 40,851 | 0 |
| LNbits (FastAPI), most of its API tests, in two parts | 1,089 | 61,334 | 0 |
| changedetection.io (Flask), its unit tests | 1,196 | 29,152 | 0 |

These are the numbers after the defects each project brought to light were repaired. An app never seen before can do worse the first time: changedetection.io gave 154 false changes, LNbits 8 in the first part and 2 in the second. Those 2, and one on Bugsink, are matters of chance that a second run of the new version sets aside, by itself. The rows from llm on, and that of Bugsink, were measured with 0.4.0.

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
| The last seven of the table above | 957 | 946 | 0 | 11 |
| **Total** | 33,166 | 32,969 | 107 | 90 |

"Vary by themselves" are values that already differ between the two runs of the old version, so there is nothing to compare them with. Of the 90 silent ones, 59 are database reads of datasette that already run more or fewer times by chance, which a note names, 10 are answers of outside servers, which are listed apart, and 8 are lines that a background task of changedetection.io or LNbits writes in its log at moments of its own, which a note names too.

The second goes through the whole tool: 136 small edits made at random by a script in three of those apps, one at a time: 112 were reported, 13 fell on lines that no test runs (and the report said so), 2 gave the same value as before. The other 9 were silent; read one by one, they change nothing the tests could see. Of 43 changes written by hand as those a reviewer would want to see, 36 are reported and 7 are among the [limits](LIMITS.md).

One machine, December 2026. An app unlike these can still surprise it: [say so](https://github.com/Mic52M/pentimenti/issues/new/choose) if yours does. The log of every defect found, with its cause, is in [`ITERATIONS.md`](ITERATIONS.md).

## Short reports

One cause often shows in many places. The report says each repetition once, and `--json` keeps every case:

- the same change on several routes is one entry, with the routes: `recipeIngredient lost 1 item [on 24 routes: …]`;
- one column or parameter whose value changes in many cases (ids that shifted because fewer rows were inserted before, or every parameter of a bulk insert after one row went missing) is one entry with the number of cases and an example.

On Mealie commit 73de46a, which stops creating a placeholder ingredient and step in new recipes, the report went from 178 entries in behaviour and 206 in reads to 19 and 16.
