# Four changes that did something else

Four commits of open source projects that caused a problem, which each project has since found and repaired. pentimenti runs on the commit that caused it. In all four the problem is in the report, and the project's own repair makes it go away.

The scenarios were written knowing what to look for, so this shows what the report says once a scenario takes the right path, not that anyone would have written it that day. [With the projects' own tests alone](#with-the-projects-own-tests-alone), pentimenti reports one of the four.

To run one: clone the project, check out the commit, install it as its docs say, plus pentimenti, and copy the scenario where the command expects it.

## RomM: the message names one task, the code changes another

[06cafd4b1](https://github.com/rommapp/romm/commit/06cafd4b1) says "fix cron_string in update_switch_titledb". It changes one line, in the task that removes the images of deleted games. The scenarios, in [test_romm_06cafd4.py](test_romm_06cafd4.py), start both tasks with the default settings, where both are off.

```bash
pentimenti 06cafd4b1~1 06cafd4b1 --cwd backend -s backend/tests/tasks/test_romm_06cafd4.py     # needs RomM's test database and Redis
```

```console
EXPECTATIONS
2 of 2 expectations not met.
 * FAIL test_the_cleanup_of_files_stays_as_configured (expected same)
     expected no change, but: info romm no longer happens, HSET rq:job:<uuid> now also happens, ZADD
     rq:scheduler:scheduled_jobs now also happens
 * FAIL test_the_switch_index_is_scheduled (expected change)
     expected a change, none observed
```

The Switch task does as before. The one that deletes files is now scheduled though its setting is off, and runs if another scheduled task is on, since only then does the scheduler start. Released in 5.1.0, repaired by [426be64dc](https://github.com/rommapp/romm/commit/426be64dc) before 5.1.1.

## RomM: a faster gallery, and downloads that fail

[#3425](https://github.com/rommapp/romm/pull/3425), written with an agent, stops the gallery from loading every file of every game. The scenarios, in [test_romm_9b97e32.py](test_romm_9b97e32.py), open the gallery and a game, and download a game of one file and one of two.

```bash
pentimenti 9b97e32f5~1 9b97e32f5 --cwd backend -s backend/tests/endpoints/roms/test_romm_9b97e32.py     # needs RomM's test database and Redis
```

```console
Verdict: 1 of 3 claims not met, 1 scenario now fails, no risk found, 1 changed line never executed.
...
RESPONSES
 * GET /api/roms/*/content/test_rom.zip: status  [1 scenario, e.g. test_download_a_game_of_two_discs]
     was: 200 - 1 /library/test_platform_slug/roms/test_rom.zip/disc1.bin disc1.bin - 1 /library/test_platform_slug/roms/test_rom.zip/disc2.bin disc2.bin 8e550dfa 19 /de…
     now: raised DetachedInstanceError Parent instance <RomFile at <addr>> is not bound to a Session; lazy load operation of attribute 'rom' cannot proceed (Background o…
 * GET /api/roms: field removed items[].files  [1 scenario, e.g. test_the_gallery]
```

The second change is the one the pull request declares. The first is not. It was in the 4.9.0 alphas, repaired by [342857b14](https://github.com/rommapp/romm/commit/342857b14) before the first beta.

## Datasette: a title from a private table

[35b528d](https://github.com/simonw/datasette/commit/35b528d), written with an agent, lists on a row's page the rows of other tables that point at it. In [test_datasette_35b528d.py](test_datasette_35b528d.py) a visitor who may not see `books` opens the page of an author.

```bash
pentimenti 35b528d~1 35b528d -s tests/test_datasette_35b528d.py
```

```console
RESPONSES
 * GET /data/authors/*: body  [1 scenario, e.g. test_a_visitor_opens_the_author_page]
     was: Close id 1 name Ada Referenced by 1 reviews row via author_id
     now: Close id 1 name Ada Related rows reviews where author_id = this 1 total Unannounced novel
```

"Unannounced novel" is the title of a book, from the table the visitor may not see. pentimenti does not know that: it shows the page before and after, and a person has to notice. Released in 1.0a46, repaired by [fa9b9b9](https://github.com/simonw/datasette/commit/fa9b9b9) in 1.0a47.

## beets: a clean-up that stops an import

[4260162d](https://github.com/beetbox/beets/commit/4260162d) says "Remove all Python 2 references". [test_beets_4260162.py](test_beets_4260162.py) imports an album from its folder, and from the log of an earlier import.

```bash
pentimenti 4260162d~1 4260162d -s test/test_beets_4260162.py
```

```console
FILES
 * mkdir /tmp/*/libdir/Tag Artist no longer happens  [1 scenario, e.g. test_the_paths_of_an_earlier_log]
 * mkdir /tmp/*/libdir/Tag Artist/Tag Album no longer happens  [1 scenario, e.g. test_the_paths_of_an_earlier_log]
 * write /tmp/*/libdir/Tag Artist/Tag Album/Tag Track 1.mp3 no longer happens  [1 scenario, e.g. test_the_paths_of_an_earlier_log]
...
SCENARIOS THAT NOW FAIL
 * test_the_paths_of_an_earlier_log: beets.ui.UserError: none of the paths are importable (beets/ui/commands.py:1388)
```

A variable got a new name, and one check kept the old one: `import --from-logfile` always failed. Released in 2.4.0 in September 2025, repaired by [2ef77852](https://github.com/beetbox/beets/commit/2ef77852) in 2.6.0, in February 2026.

## With the projects' own tests alone

| Change | Tests that ran | What the report said |
|---|---|---|
| RomM 06cafd4b1 | `tests/tasks` | The new job in Redis, and two tests that now fail |
| RomM #3425 | `tests/endpoints/roms`, `tests/models`, `tests/handler/test_db_handler.py` | Nothing on downloads: no test downloads a game of several files. Only the field that left the gallery |
| Datasette 35b528d | Four files, 732 tests | The new pages, but no test has a private table there |
| beets 4260162d | `test_ui.py`, `test_importer.py` and two plugins, 315 tests | No outside effect changed. The lines at fault are under "Not observed": `beets/ui/commands.py: 1358, 1362, 1383, 1390` |

So when a report says nothing changed, "Not observed" is the part to read: it says where a scenario is missing.
