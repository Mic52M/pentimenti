# Context

A summary of the research of December 15, 2026 that led to this project.

## Goal
A useful, technically serious open-source project in the agent space, which gives visibility and could later become a company. No paper. Validation online only, without interviews or outreach.

## Why this idea
- Agents write code faster than a person can understand its effects. In a 2026 LeadDev survey, 45% name review as their main bottleneck.
- The existing attempts found are small. doppeldiff compares isolated functions on generated inputs. RealDiff and BeTell start from existing tests.
- Of 592 functions changed in four real projects, by a rough estimate, about one in ten is isolated and has no effects. The others need to watch the database, the network, email.
- Keploy and Tusk Drift already record traffic and queries, but they start from real traffic and look for regressions. They are the competitors that could add this feature.

## What was ruled out
An index or navigation layer for agents, contracts on the effects of actions, tool-call correctness in open models, file transfer between agents (an MCP standard is coming), multiple accounts, session sync, filter coverage in MCP gateways. Common reason: a crowded space, a standard on the way, or almost no demand.

## What was measured
| Same code against itself | Scenarios | Effects | False changes |
|---|---|---|---|
| Healthchecks (Django) | 1,796 | 46,069 | 0 |
| Mealie (FastAPI, four test folders) | 418 | 53,025 | 0 |

- One measurement per app, on one machine, with SQLite.
- Without masking, 95% of Healthchecks tests differed with identical code.
- Five scenarios written by an agent that read only the code of five Mealie commits (`examples/mealie`): the effect showed in all five. The same agent wrote the tool, so the evidence is weak.
- On large commits the report was still long: one case produced 128 entries (fixed on December 19, see the roadmap).

## Positioning (December 16, 2026)
See `docs/MARKET.md`. In short: AI reviewers read the diff; since late 2026 some (CodeRabbit Verify, Greptile TREX) run the app, but in the cloud and through a browser, without a base/head comparison or backend effects. Nobody turns what a change claims into checks that run. In real use the most valuable findings were claims that turned out false, but they showed only as an absence. Hence `pentimenti.expect("change"|"same", where=...)`: the scenario states what must change, and the report says whether it did. No model judgement: only "changed or not, and where".

## Technical lessons
- iCloud creates copies of edited files (`cli 2.py`). One ended up in a commit through `git add -A`; `.gitignore` now excludes them. Check `git status` before every commit.
- Automatic garbage collection changes which queries SQLAlchemy runs: it is turned off and run between scenarios instead.
- If the suite sets its own clock, the recorder must not touch it.
- `time_machine` is also a pytest plugin and must be imported after pytest.
- "Not observed" depends on what the head run recorded, not on pentimenti's own Python: before, with the project below 3.12 and pentimenti above, every line showed as never executed. Now the report says the section is unavailable and why.
- On macOS, if the project sits in a folder synced by iCloud (Documents, Desktop), iCloud marks files in `.venv` as hidden and Python 3.13 ignores hidden `.pth` files: an `-e` install stops being found. For pentimenti the venv lives in `~/.venvs/pentimenti` and `.venv` is a link.
- The pinned clock keeps moving: millisecond timestamps (13 digits) can differ by 1 ms between base and head even when the two base runs agree. They are now masked like those in seconds, also when JSON responses carry them as numbers rather than text.
- With `--cwd` the changed lines are named from the repository root, but the recorder runs in the subfolder: without `PENTIMENTI_ROOT` every line showed as never executed. Found at the first real use.
- An entry that groups several scenarios must be true for each of them. Grouping used to be by field: two scenarios with opposite changes (blocked → approved and approved → blocked) became one entry, with the "was/now" of one and the example name of the other. Now before and after are part of the key. The report can get longer when values change from scenario to scenario: that is the price of correctness.
- Tokens that carry a checksum or signature must be masked whole, not in pieces.
