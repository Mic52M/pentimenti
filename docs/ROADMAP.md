# Next steps

In order. Each step has a condition that says when it is done.

**December 16, 2026, maintainer's decision:** step 1 closes with 10 uses without the maintainer's review (no time to assess them). The goal now: a v0 open-source release on GitHub that works without defects. Positioning chosen after the analysis in `docs/MARKET.md`: check what a change claims, by running the old and new version and watching backend effects. The central feature added is `pentimenti.expect`.

A **use** is one change examined: a commit, or uncommitted work, whatever the number of scenarios written to examine it.

1. **Real use.** Try it on a Python project of the maintainer's, with the skill in `.claude/skills/pentimenti`. Note each use in a usage diary, kept outside the repository because it discusses private projects: what it showed, what was noise, what was missing.
   *Done when* at least 10 uses are noted and at least one revealed something that had not been noticed. If that has not happened after 10 uses, stop and rethink the idea.
2. **PostgreSQL.** *Done on December 18, 2026: Healthchecks 0, Mealie 3 out of 334,153 effects with autovacuum off.* Try with a real database: a clean database for each of the three runs, the psycopg and asyncpg drivers, SQLAlchemy's async engine.
   *Done when* `pentimenti HEAD HEAD` says zero changes on a real app on PostgreSQL.
3. **Short reports.** *Done on December 19, 2026: 73de46a from 178 behaviour entries to 19 (reads from 206 to 16).* Group the consequences of one cause: a request that is now refused drags along dozens fewer writes and reads.
   *Done when* Mealie commit 73de46a goes from 128 entries to fewer than 20 without losing important information.
4. **Speed.** *Done on December 18, 2026 (cache, test selection, xdist).* With `pytest-xdist`, and by reusing the two base runs when the commit does not change.
5. **Claude Code plugin.** *Done on December 19, 2026: in `plugin/`, tried in five real sessions.* A plugin, installable from a marketplace in this repository, that lets an agent check its own change before saying it is done.
6. **Release.** Done on December 19, 2026: a real example at the top of the README, automatic checks on GitHub, version 0.1.0 on PyPI, published from GitHub releases with trusted publishing.
7. **Automatic comment on pull requests**, with the `--markdown` output. *Done on December 19, 2026: the Action run on a real pull request, comment posted and then updated on a later push.*
