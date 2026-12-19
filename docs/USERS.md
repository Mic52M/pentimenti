# Who uses pentimenti and what they want

Written on December 16, 2026, after 34 rounds of use on Healthchecks and Mealie. It starts from [MARKET.md](MARKET.md) (where the product stands) and looks from the side of the people who use it: what they need to see, in what order, with how much effort.

## Four people

**1. Someone building a Python backend with an agent (Claude Code, Cursor, Codex).** They do not write scenarios: the agent does. They want the agent to run pentimenti on its own before saying "done", and an answer they can read in five seconds: do the claims hold or not. They fear two things: losing time on setup, and false alarms. *They need:* a skill and plugin that work without configuration, a verdict at the top of the report, zero noise, speed.

**2. Someone reviewing PRs (an open-source maintainer, a tech lead).** They receive PRs written by agents that they do not want to run locally. They want a comment on the PR that says at once whether anything is dangerous: a route opened without credentials, a cookie that loses `HttpOnly`, a call to a new host, an email to new recipients, deleted data. The rest (changed texts, reordered reads) can stay folded. *They need:* the GitHub Action, a summary of risks at the top, collapsible details, the list of what was not observed.

**3. Someone running a team's platform or security.** They want a rule in CI, not a report to read: "block the PR if a new external host or a new public route appears". They want stable JSON for their tools and predictable run times. *They need:* failure conditions by category, documented JSON, parallel runs.

**4. Someone evaluating the project (a hiring manager, a Hacker News reader).** They decide in thirty seconds from the README. They want to understand the problem from the first screen and see a real case. *They need:* a README that opens with a real agent case, noise figures, a one-line install.

## What is missing today, per person

| Need | Today | Missing |
|---|---|---|
| A verdict in five seconds (1, 2) | The title counts the changes; expectations sit in a section | A verdict line that joins claims, risks and coverage |
| Risks first (2, 3) | Only "Now answered without credentials" at the top | New external hosts, new email recipients, cookies losing protections, removed security headers, deleted rows: all in one "Risks" section at the top |
| Collapsible details on the PR (2) | The Markdown lists everything | Long sections inside `<details>` |
| Rules in CI (3) | `--fail-on-change` (all or nothing) | `--fail-on risks` |
| Speed (1, 3) | Three runs in a row | Parallel runs, when the app allows them |
| First use (4) | `pip install` and `pentimenti` are enough | Fine as is; the README must say so at once |

## The report structure that follows

1. **Verdict**, one line: claims met and not, number of risks, changed lines never executed.
2. **Risks**: whatever changes the security surface or touches the outside world in a new way.
3. **Expectations**, if any.
4. **Changes** by kind: responses, writes, email, outgoing HTTP, mocked calls, files.
5. **Reads**, then **Not observed**, then the notes.

## Order of work

1. A "Risks" section with the new detectors (new hosts, new recipients, cookies, headers, deletions) and `--fail-on risks`.
2. A verdict line at the top.
3. Markdown with `<details>` for long sections.
4. `--parallel` for the three runs.
5. README: open with the agent case and the risks section.

## Status

Done on December 16, 2026: points 1, 2, 3 and 5, plus the note on edited tests and the list of new tests that also pass before the change. Point 4 (`--parallel` for the three runs) is postponed: the three runs happen at the same path on purpose, because paths end up in the effects, and many suites share a SQLite file or a port. Running the tests themselves in parallel (pytest-xdist, `manage.py test --parallel`) works since December 18.
